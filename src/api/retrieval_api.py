import functools
import os
import threading

import psycopg
from fastapi import APIRouter, Body, HTTPException, Query
from google import genai
from google.genai import errors, types
from trials_api import get_connection

router = APIRouter()

# RAG retrieval: patient -> top-k most similar inclusion criteria, searched in the
# criterion_embeddings table (pgvector) that ingester/embed_criteria.py fills.
# must match embed_criteria.py - can't import across containers, so copied here.
# a different model or size would make the patient vector incomparable to the stored ones
EMBED_MODEL = "gemini-embedding-2"
EMBED_DIMENSIONS = 768
SECTIONS = ["inclusion"]  # only inclusion criteria are embedded
VERTEX_LOCATION = os.environ.get("VERTEX_LOCATION", "global")
DEFAULT_K = 30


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


def top_criteria(conn, vector, k):
    # cosine distance (<=>) via the hnsw index; similarity = 1 - distance.
    # e.text = c.text skips embeddings that are stale (criterion text changed since)
    return conn.execute(
        """
        select c.criterion_id, c.nct_id, t.brief_title, t.overall_status, t.phase,
               c.section, c.position, c.text,
               round((1 - (e.embedding <=> %(v)s::vector))::numeric, 4)::float as similarity
        from criterion_embeddings e
        join criteria c on c.criterion_id = e.criterion_id and c.text = e.text
        join trials t on t.nct_id = c.nct_id
        where e.model = %(model)s and c.section = any(%(sections)s)
        order by e.embedding <=> %(v)s::vector
        limit %(k)s
        """,
        {"v": to_pgvector(vector), "model": EMBED_MODEL, "sections": SECTIONS, "k": k},
    ).fetchall()


def retrieve(patient, k):
    text = patient_query_text(patient)
    if not text:
        raise HTTPException(status_code=422, detail="patient has no fields to search with")
    try:
        vector = embed_query(text)
    except errors.APIError as e:
        raise HTTPException(status_code=502, detail=f"embedding failed: {e.code} {e.message}")
    try:
        with get_connection() as conn:
            rows = top_criteria(conn, vector, k)
    except psycopg.errors.UndefinedTable:
        raise HTTPException(status_code=503, detail="no criterion embeddings yet - run the embedder job")
    return {
        "patient_id": patient.get("patient_id"),
        "k": k,
        "model": EMBED_MODEL,
        "query_text": text,  # what was embedded - useful for debugging matches
        "criteria": [{"rank": i + 1, **r} for i, r in enumerate(rows)],
    }


@router.post("/patients/criteria")
def criteria_for_patient(
    patient: dict = Body(..., description="patient json, same shape as chatgpt_patients.json"),
    k: int = Query(DEFAULT_K, ge=1, le=200),
):
    # retrieval only (POST /patients/match does this as its first step).
    # the patient doesn't need to be in the patients table
    return retrieve(patient, k)


@router.get("/patients/{patient_id}/criteria")
def criteria_for_stored_patient(patient_id: str, k: int = Query(DEFAULT_K, ge=1, le=200)):
    # same search for a patient already in the patients table (e.g. the synthetic P001-P100)
    with get_connection() as conn:
        row = conn.execute("select record from patients where patient_id = %s", (patient_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"patient {patient_id} not found")
    return retrieve(row["record"], k)
