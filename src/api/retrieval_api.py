import functools
import logging
import os
import threading

import psycopg
from auth import current_user
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from google import genai
from google.genai import errors, types
from patients_api import stored_patient
from rag_filters import (
    TAG_MODEL,
    TAG_VERSION,
    demographic_rows,
    excluded_trials,
    patient_facts,
)
from trials_api import get_connection

router = APIRouter()
log = logging.getLogger("triage.retrieval")

# RAG retrieval: patient -> top-k most similar inclusion criteria, searched in the
# criterion_embeddings table (pgvector) that ingester/embed_criteria.py fills.
# must match embed_criteria.py - can't import across containers, so copied here.
# a different model or size would make the patient vector incomparable to the stored ones
EMBED_MODEL = "gemini-embedding-2"
EMBED_DIMENSIONS = 768
SECTIONS = ["inclusion"]  # only inclusion criteria are embedded
VERTEX_LOCATION = os.environ.get("VERTEX_LOCATION", "global")
# 50, not 30: the gemini rerank (matching_api.py step 2) picks the candidates from what's
# retrieved, so retrieving more gives it more to choose from
DEFAULT_K = 50
# demographic pre-filter (rag_filters.py): drop trials the patient fails on age / pregnancy
# before searching. on by default; ?demo_filter=false turns it off per request (for the eval)
DEMO_FILTER = os.environ.get("RAG_DEMO_FILTER", "1") == "1"
# 2nd search: patient -> trial profiles (title + conditions + brief summary, trial_embeddings).
# finds trials whose purpose fits the patient even when no single criterion looks like the
# patient; matching_api.py merges both searches by nct_id. ?trial_search=false turns it off
TRIAL_SEARCH = os.environ.get("RAG_TRIAL_SEARCH", "1") == "1"
TRIAL_K = int(os.environ.get("RAG_TRIAL_K", "20"))  # trials from the profile search
# a trial found only by its profile has no retrieved criteria - its best-matching few are
# fetched so the rerank and the semantic score have something to go on
TRIAL_CRITERIA = 3


_client_lock = threading.Lock()


@functools.cache
def _make_genai_client():
    return genai.Client(vertexai=True, project=os.environ.get("GCP_PROJECT"),
                        location=VERTEX_LOCATION)


def get_genai_client():
    # one client for the whole api process (vertex ai, logged in w the service account
    # key in GOOGLE_APPLICATION_CREDENTIALS). created on first use, so the api still
    # starts - and its tests run - w/o gcp access.
    # the lock: functools.cache alone isn't thread-safe - two requests arriving together
    # right after startup could each create a client, and the one the cache dropped gets
    # garbage-collected, which closes its connection while that request is still using it
    # ("Cannot send a request, as the client has been closed")
    with _client_lock:
        return _make_genai_client()


def patient_query_text(p):
    # patient json (same shape as data/patients/chatgpt_patients.json and the frontend's
    # toPatient()) -> one text describing the patient, for embedding. unknown (null /
    # empty) fields are left out rather than written as "None"
    parts = []

    def add(label, value):
        if value not in (None, "", [], {}):
            parts.append(f"{label}: {value}")

    if p.get("one_line_summary"):
        parts.append(p["one_line_summary"].rstrip(". "))  # parts get joined w ". " below
    add("age", p.get("age"))
    add("sex", p.get("sex"))
    add("menopausal status", p.get("menopausal_status"))
    add("histology", p.get("histology"))
    add("stage", p.get("stage"))
    add("TNM", p.get("TNM"))
    add("ER", p.get("ER"))
    add("PR", p.get("PR"))
    add("HER2", p.get("HER2"))
    add("Ki-67 %", p.get("Ki-67_percent"))
    add("germline BRCA1/2", p.get("germline_BRCA1_2_status"))
    # frontend-only field: {"PIK3CA": "detected", ...}
    genomics = p.get("tumor_genomics") or {}
    add("tumor genomics", ", ".join(f"{k} {v}" for k, v in genomics.items() if v))
    add("metastatic sites", ", ".join(s.get("site") or "" for s in p.get("metastatic_sites") or []))
    cns = p.get("brain_CNS_metastases") or {}
    if cns.get("present") is not None:
        add("brain/CNS metastases", "present" if cns["present"] else "none")
        if cns["present"]:
            add("brain metastases treated", cns.get("treated"))
            add("brain metastases stable", cns.get("stable"))
    add("ECOG performance status", p.get("ECOG_performance_status"))
    add("LVEF %", p.get("LVEF_percent"))
    treatments = [
        f"{t.get('drug_or_procedure')} ({t.get('setting') or 'setting unknown'}"
        + (f", line {t['line']}" if t.get("line") else "")
        + f", {t.get('reason_stopped') or ('ongoing' if not t.get('end_date') else 'stopped')})"
        for t in p.get("treatment_history") or []
    ]
    add("treatment history", "; ".join(treatments))
    add("surgeries", "; ".join(s.get("procedure") or "" for s in p.get("surgeries") or []))
    add("radiation", "; ".join(r.get("site") or "" for r in p.get("radiation") or []))
    labs = {k: v for k, v in (p.get("recent_labs") or {}).items() if k != "date" and v is not None}
    add("recent labs", ", ".join(f"{k} {v}" for k, v in labs.items()))
    add("comorbidities", "; ".join(p.get("comorbidities") or []))
    add("current medications", "; ".join(p.get("current_medications") or []))
    add("pregnancy/contraception", p.get("pregnancy_contraception_status"))
    return ". ".join(parts)


def embed_query(text):
    # gemini-embedding-2's format for search queries - pairs w the "title: none | text: ..."
    # document format the criteria were embedded with
    result = get_genai_client().models.embed_content(
        model=EMBED_MODEL,
        contents=f"task: search result | query: {text}",
        config=types.EmbedContentConfig(output_dimensionality=EMBED_DIMENSIONS),
    )
    return result.embeddings[0].values


def to_pgvector(values):
    return "[" + ",".join(str(v) for v in values) + "]"


def top_criteria(conn, vector, k, exclude_trials=()):
    # cosine distance (<=>) via the hnsw index; similarity = 1 - distance.
    # e.text = c.text skips embeddings that are stale (criterion text changed since).
    # exclude_trials: left out entirely (demographic filter). each criterion comes w its qwen
    # tags (types + items) for the gemini rerank - null if untagged, or if the tag is stale
    # pgvector filters *after* the hnsw index scan, which only returns hnsw.ef_search rows
    # (default 40) - w filters that can leave fewer than k, so look at more rows
    conn.execute(f"set local hnsw.ef_search = {min(1000, max(200, 10 * k))}")
    return conn.execute(
        """
        select c.criterion_id, c.nct_id, t.brief_title, t.overall_status, t.phase,
               c.section, c.position, c.text, l.types as tag_types, l.items as tag_items,
               round((1 - (e.embedding <=> %(v)s::vector))::numeric, 4)::float as similarity
        from criterion_embeddings e
        join criteria c on c.criterion_id = e.criterion_id and c.text = e.text
        join trials t on t.nct_id = c.nct_id
        left join llm_criteria l on l.criterion_id = c.criterion_id and l.text = c.text
            and l.model = %(tag_model)s and l.prompt_version = %(tag_version)s and l.valid_json
        where e.model = %(model)s and c.section = any(%(sections)s)
          and not (c.nct_id = any(%(exclude)s))
        order by e.embedding <=> %(v)s::vector
        limit %(k)s
        """,
        {"v": to_pgvector(vector), "model": EMBED_MODEL, "sections": SECTIONS, "k": k,
         "tag_model": TAG_MODEL, "tag_version": TAG_VERSION,
         "exclude": list(exclude_trials)},
    ).fetchall()


def top_trials(conn, vector, n, exclude_trials=()):
    # patient vector -> the n closest trial profiles. no staleness check (unlike criteria):
    # the profile is built in python (embed_criteria.profile_text), and the embedder
    # re-embeds changed ones on its next run
    conn.execute(f"set local hnsw.ef_search = {min(1000, max(200, 10 * n))}")
    return conn.execute(
        """
        select e.nct_id, t.brief_title,
               round((1 - (e.embedding <=> %(v)s::vector))::numeric, 4)::float as similarity
        from trial_embeddings e
        join trials t on t.nct_id = e.nct_id
        where e.model = %(model)s and not (e.nct_id = any(%(exclude)s))
        order by e.embedding <=> %(v)s::vector
        limit %(n)s
        """,
        {"v": to_pgvector(vector), "model": EMBED_MODEL, "n": n, "exclude": list(exclude_trials)},
    ).fetchall()


def best_criteria_of(conn, vector, nct_ids, per_trial=TRIAL_CRITERIA):
    # each trial's per_trial most similar inclusion criteria, same columns as top_criteria.
    # exact distances over just these trials' criteria (a few hundred rows), no index needed
    if not nct_ids:
        return []
    return conn.execute(
        """
        select * from (
            select c.criterion_id, c.nct_id, t.brief_title, t.overall_status, t.phase,
                   c.section, c.position, c.text, l.types as tag_types, l.items as tag_items,
                   round((1 - (e.embedding <=> %(v)s::vector))::numeric, 4)::float as similarity,
                   row_number() over (partition by c.nct_id order by e.embedding <=> %(v)s::vector) as n
            from criterion_embeddings e
            join criteria c on c.criterion_id = e.criterion_id and c.text = e.text
            join trials t on t.nct_id = c.nct_id
            left join llm_criteria l on l.criterion_id = c.criterion_id and l.text = c.text
                and l.model = %(tag_model)s and l.prompt_version = %(tag_version)s and l.valid_json
            where e.model = %(model)s and c.section = any(%(sections)s) and c.nct_id = any(%(ids)s)
        ) x where n <= %(per)s
        order by similarity desc
        """,
        {"v": to_pgvector(vector), "model": EMBED_MODEL, "sections": SECTIONS, "ids": list(nct_ids),
         "per": per_trial, "tag_model": TAG_MODEL, "tag_version": TAG_VERSION},
    ).fetchall()


def retrieve(patient, k, demo_filter=None, trial_search=None):
    demo = DEMO_FILTER if demo_filter is None else demo_filter
    by_trial = TRIAL_SEARCH if trial_search is None else trial_search
    text = patient_query_text(patient)
    if not text:
        raise HTTPException(status_code=422, detail="patient has no fields to search with")
    try:
        vector = embed_query(text)
    except errors.APIError as e:
        raise HTTPException(status_code=502, detail=f"embedding failed: {e.code} {e.message}")
    try:
        with get_connection() as conn:
            excluded = excluded_trials(demographic_rows(conn), patient_facts(patient)) if demo else {}
            rows = top_criteria(conn, vector, k, excluded)
            trials, extra = [], []
            if by_trial:
                try:
                    with conn.transaction():  # savepoint: a failure here leaves the criteria results usable
                        trials = top_trials(conn, vector, TRIAL_K, excluded)
                except psycopg.errors.UndefinedTable:
                    # embedder not re-run since trial_embeddings was added -> criteria search only
                    log.warning("no trial_embeddings table yet - run the embedder; criteria search only")
                found = {r["nct_id"] for r in rows}
                extra = best_criteria_of(conn, vector, [t["nct_id"] for t in trials if t["nct_id"] not in found])
                for c in extra:
                    del c["n"]
    except psycopg.errors.UndefinedTable:
        raise HTTPException(status_code=503, detail="no embeddings yet - run the embedder job")
    return {
        "patient_id": patient.get("patient_id"),
        "k": k,
        "model": EMBED_MODEL,
        "query_text": text,  # what was embedded - useful for debugging matches
        "criteria": [{"rank": i + 1, **r} for i, r in enumerate(rows)],
        # 2nd search (trial profiles), best first; [] if off
        "trials": [{"rank": i + 1, **t} for i, t in enumerate(trials)],
        # best criteria of the trials only the profile search found (not in "criteria")
        "trial_criteria": extra,
        # whether the demographic filter ran, and the trials it removed (w why)
        "filters": {"demo_filter": demo, "trial_search": by_trial, "tag_model": TAG_MODEL,
                    "tag_version": TAG_VERSION, "excluded_trials": excluded},
    }


@router.post("/patients/criteria")
def criteria_for_patient(
    patient: dict = Body(..., description="patient json, same shape as chatgpt_patients.json"),
    k: int = Query(DEFAULT_K, ge=1, le=200),
    demo_filter: bool | None = Query(None, description="drop trials the patient fails on age/pregnancy"),
    trial_search: bool | None = Query(None, description="also search trial profiles (title + summary)"),
):
    # retrieval only (POST /patients/match does this as its first step).
    # the patient doesn't need to be in the patients table
    return retrieve(patient, k, demo_filter, trial_search)


@router.get("/patients/{patient_id}/criteria")
def criteria_for_stored_patient(patient_id: str, k: int = Query(DEFAULT_K, ge=1, le=200),
                                demo_filter: bool | None = None, trial_search: bool | None = None,
                                user: str = Depends(current_user)):
    # same search for a patient already in the patients table: a synthetic one (P001-P100) or
    # one this user saved. someone else's -> 404 (stored_patient)
    with get_connection() as conn:
        record = stored_patient(conn, patient_id, user)
    return retrieve(record, k, demo_filter, trial_search)
