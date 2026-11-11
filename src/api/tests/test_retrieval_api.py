import json
import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres (has pgvector), no docker needed

SRC = os.path.join(os.path.dirname(__file__), "..", "..")
DIMS = 768


def one_hot(i):
    v = [0.0] * DIMS
    v[i] = 1.0
    return v


# fake db: one trial, 3 inclusion criteria + 1 exclusion, each embedding pointing in its
# own direction (one-hot), so a query vector has an exact nearest neighbour.
# the exclusion criterion is embedded too, to check the search filters it out
CRITERIA = [
    ("NCT00000001-inclusion-0", "inclusion", 0, "HER2-positive breast cancer", 0),
    ("NCT00000001-inclusion-1", "inclusion", 1, "ECOG 0-1", 1),
    ("NCT00000001-inclusion-2", "inclusion", 2, "Age 18 or older", 2),
    ("NCT00000001-exclusion-3", "exclusion", 3, "Active brain metastases", 3),
]

PATIENT = {
    "patient_id": "P001", "age": 54, "sex": "female", "stage": "IV", "HER2": "positive",
    "ER": "positive (90%)", "PR": None, "ECOG_performance_status": 1, "LVEF_percent": None,
    "metastatic_sites": [{"site": "bone", "details": "spine"}],
    "brain_CNS_metastases": {"present": False, "treated": False, "stable": None},
    "treatment_history": [{"drug_or_procedure": "trastuzumab", "setting": "metastatic", "line": 1,
                           "start_date": "2024-01-01", "end_date": None, "reason_stopped": None}],
    "recent_labs": {"date": "2026-10-01", "ANC_x10_9_per_L": 1.7, "AST_U_per_L": None},
    "comorbidities": ["hypertension"],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"

    import app  # imported here, after env vars are set
    import retrieval_api
    import trials_api

    with trials_api.get_connection() as conn:
        # schemas live w the jobs that own the tables (same repo, so fine for a local test)
        for path in ("ingester/schema.sql", "ingester/embeddings_schema.sql", "patients/schema.sql"):
            with open(os.path.join(SRC, path)) as f:
                conn.execute(f.read())
        conn.execute("insert into trials (nct_id, brief_title, overall_status) values "
                     "('NCT00000001', 'Fake Trial', 'RECRUITING')")
        for cid, section, pos, text, axis in CRITERIA:
            conn.execute("insert into criteria (criterion_id, nct_id, section, position, text) "
                         "values (%s, 'NCT00000001', %s, %s, %s)", (cid, section, pos, text))
            conn.execute("insert into criterion_embeddings (criterion_id, model, text, embedding) "
                         "values (%s, 'gemini-embedding-2', %s, %s::vector)",
                         (cid, text, retrieval_api.to_pgvector(one_hot(axis))))
        conn.execute("insert into patients (patient_id, record) values ('P001', %s)", (json.dumps(PATIENT),))

    # no gemini call in tests: every query embeds to the "ECOG 0-1" direction, slightly
    # tilted toward "HER2-positive" so the ranking is fully determined
    calls = []

    def fake_embed(text):
        calls.append(text)
        v = one_hot(1)
        v[0] = 0.5
        return v

    monkeypatch.setattr(retrieval_api, "embed_query", fake_embed)

    from fastapi.testclient import TestClient
    c = TestClient(app.app)
    c.embed_calls = calls
    return c


def test_post_returns_ranked_inclusion_criteria_only(client):
    r = client.post("/patients/criteria", json=PATIENT)
    assert r.status_code == 200
    body = r.json()
    texts = [c["text"] for c in body["criteria"]]
    assert texts == ["ECOG 0-1", "HER2-positive breast cancer", "Age 18 or older"]  # no exclusion
    assert [c["rank"] for c in body["criteria"]] == [1, 2, 3]
    assert body["criteria"][0]["similarity"] > body["criteria"][1]["similarity"]
    assert body["criteria"][0]["nct_id"] == "NCT00000001"
    assert body["criteria"][0]["brief_title"] == "Fake Trial"
    assert body["patient_id"] == "P001" and body["k"] == 50


def test_k_limits_results(client):
    r = client.post("/patients/criteria?k=1", json=PATIENT)
    assert [c["text"] for c in r.json()["criteria"]] == ["ECOG 0-1"]


def test_stored_patient_by_id(client):
    r = client.get("/patients/P001/criteria")
    assert r.status_code == 200
    assert r.json()["criteria"][0]["text"] == "ECOG 0-1"


def test_unknown_patient_is_404(client):
    assert client.get("/patients/NOPE/criteria").status_code == 404


def test_empty_patient_is_422(client):
    assert client.post("/patients/criteria", json={"patient_id": "X"}).status_code == 422
    assert client.embed_calls == []  # nothing to embed -> no gemini call


def test_stale_embedding_not_returned(client):
    # criterion text changed since it was embedded -> its old vector is skipped
    import trials_api
    with trials_api.get_connection() as conn:
        conn.execute("update criteria set text = 'ECOG 0-2' where criterion_id = 'NCT00000001-inclusion-1'")
    texts = [c["text"] for c in client.post("/patients/criteria", json=PATIENT).json()["criteria"]]
    assert "ECOG 0-2" not in texts and "ECOG 0-1" not in texts


def test_query_text_includes_known_fields_and_skips_unknown():
    import retrieval_api
    text = retrieval_api.patient_query_text(PATIENT)
    for expected in ["age: 54", "HER2: positive", "stage: IV", "ECOG performance status: 1",
                     "metastatic sites: bone", "brain/CNS metastases: none",
                     "trastuzumab (metastatic, line 1, ongoing)", "ANC_x10_9_per_L 1.7", "hypertension"]:
        assert expected in text
    assert "None" not in text and "PR:" not in text and "LVEF" not in text and "AST" not in text


def test_summary_period_not_doubled():
    import retrieval_api
    text = retrieval_api.patient_query_text({"one_line_summary": "54-year-old woman.", "age": 54})
    assert text == "54-year-old woman. age: 54"


# ---------- criterion tags in retrieval (rag_filters.py) ----------

TAG = ("Qwen/Qwen2.5-1.5B-Instruct+lora_n1500", "v4")


def tag(conn, cid, text, types, items):
    conn.execute("insert into llm_criteria (criterion_id, model, prompt_version, text, types, items, valid_json) "
                 "values (%s, %s, %s, %s, %s, %s, true)", (cid, *TAG, text, types, json.dumps(items)))


@pytest.fixture
def tagged(client):
    # the fake trial requires age 18+ (tagged demographic), plus a 2nd trial for ages 60+ only
    import retrieval_api
    import trials_api
    with trials_api.get_connection() as conn:
        tag(conn, "NCT00000001-inclusion-2", "Age 18 or older", ["demographic", "numeric"],
            [{"concept": "age", "negated": False, "threshold": ">= 18 years", "time_window": None}])
        conn.execute("insert into trials (nct_id, brief_title, overall_status) values "
                     "('NCT00000002', 'Older Adults Trial', 'RECRUITING')")
        for cid, pos, text, axis in [("NCT00000002-inclusion-0", 0, "Age 60 years or older", 4),
                                     ("NCT00000002-inclusion-1", 1, "ECOG 0-2", 5)]:
            conn.execute("insert into criteria (criterion_id, nct_id, section, position, text) "
                         "values (%s, 'NCT00000002', 'inclusion', %s, %s)", (cid, pos, text))
            conn.execute("insert into criterion_embeddings (criterion_id, model, text, embedding) "
                         "values (%s, 'gemini-embedding-2', %s, %s::vector)",
                         (cid, text, retrieval_api.to_pgvector(one_hot(axis))))
        tag(conn, "NCT00000002-inclusion-0", "Age 60 years or older", ["demographic", "numeric"],
            [{"concept": "age", "negated": False, "threshold": "60 years or older", "time_window": None}])
    return client


def trials_in(body):
    return {c["nct_id"] for c in body["criteria"]}


def test_demo_filter_on_by_default_removes_trial_patient_is_too_young_for(tagged):
    body = tagged.post("/patients/criteria", json=PATIENT).json()  # patient is 54
    assert trials_in(body) == {"NCT00000001"}
    assert body["filters"]["demo_filter"] is True
    assert body["filters"]["excluded_trials"] == {"NCT00000002": "age 54 outside required 60"}


def test_demo_filter_can_be_turned_off(tagged):
    body = tagged.post("/patients/criteria?demo_filter=false", json=PATIENT).json()
    assert trials_in(body) == {"NCT00000001", "NCT00000002"}
    assert body["filters"]["excluded_trials"] == {}


def test_demo_filter_keeps_trials_when_age_unknown(tagged):
    body = tagged.post("/patients/criteria", json={**PATIENT, "age": None}).json()
    assert trials_in(body) == {"NCT00000001", "NCT00000002"}


def test_criteria_come_with_their_tags(tagged):
    by_text = {c["text"]: c for c in tagged.post("/patients/criteria", json=PATIENT).json()["criteria"]}
    assert by_text["Age 18 or older"]["tag_types"] == ["demographic", "numeric"]
    assert by_text["Age 18 or older"]["tag_items"][0]["threshold"] == ">= 18 years"
    assert by_text["ECOG 0-1"]["tag_types"] is None  # untagged


def test_stale_tag_is_not_returned(tagged):
    # criterion re-worded since qwen tagged it -> its old tag doesn't describe it any more
    import trials_api
    with trials_api.get_connection() as conn:
        conn.execute("update llm_criteria set text = 'Age 21 or older' where criterion_id = 'NCT00000001-inclusion-2'")
    by_text = {c["text"]: c for c in tagged.post("/patients/criteria", json=PATIENT).json()["criteria"]}
    assert by_text["Age 18 or older"]["tag_types"] is None


# ---------- trial profile search (trial_embeddings) ----------

@pytest.fixture
def profiles(client):
    # 2nd trial whose criteria point away from the query (axes 6, 7) - the criteria search ranks
    # it last - but whose profile points right at the query, so only the profile search finds it
    import retrieval_api
    import trials_api
    with trials_api.get_connection() as conn:
        conn.execute("insert into trials (nct_id, brief_title, overall_status) values "
                     "('NCT00000003', 'GnRHa Fertility Trial', 'RECRUITING')")
        for cid, pos, text, axis in [("NCT00000003-inclusion-0", 0, "Planned chemotherapy", 6),
                                     ("NCT00000003-inclusion-1", 1, "Wishes to preserve fertility", 7),
                                     ("NCT00000003-inclusion-2", 2, "Premenopausal", 8),
                                     ("NCT00000003-inclusion-3", 3, "Age 18-45", 9)]:
            conn.execute("insert into criteria (criterion_id, nct_id, section, position, text) "
                         "values (%s, 'NCT00000003', 'inclusion', %s, %s)", (cid, pos, text))
            conn.execute("insert into criterion_embeddings (criterion_id, model, text, embedding) "
                         "values (%s, 'gemini-embedding-2', %s, %s::vector)",
                         (cid, text, retrieval_api.to_pgvector(one_hot(axis))))
        for nct, axis in [("NCT00000003", 1), ("NCT00000001", 10)]:
            conn.execute("insert into trial_embeddings (nct_id, model, text, embedding) "
                         "values (%s, 'gemini-embedding-2', 'profile', %s::vector)",
                         (nct, retrieval_api.to_pgvector(one_hot(axis))))
    return client


def test_profile_search_finds_trial_the_criteria_search_misses(profiles):
    body = profiles.post("/patients/criteria?k=3", json=PATIENT).json()
    assert trials_in(body) == {"NCT00000001"}  # criteria search alone: only trial 1
    assert [t["nct_id"] for t in body["trials"]] == ["NCT00000003", "NCT00000001"]
    assert body["trials"][0]["similarity"] > body["trials"][1]["similarity"]
    assert body["filters"]["trial_search"] is True
    # trial 3 is profile-only -> its best TRIAL_CRITERIA criteria come along; trial 1's don't
    extra = body["trial_criteria"]
    assert {c["nct_id"] for c in extra} == {"NCT00000003"} and len(extra) == 3
    assert "n" not in extra[0] and "tag_types" in extra[0]


def test_profile_search_can_be_turned_off(profiles):
    body = profiles.post("/patients/criteria?trial_search=false", json=PATIENT).json()
    assert body["trials"] == [] and body["trial_criteria"] == []
    assert body["filters"]["trial_search"] is False


def test_profile_search_respects_demo_filter(profiles):
    import trials_api
    with trials_api.get_connection() as conn:
        tag(conn, "NCT00000003-inclusion-3", "Age 18-45", ["demographic", "numeric"],
            [{"concept": "age", "negated": False, "threshold": "18-45 years", "time_window": None}])
    body = profiles.post("/patients/criteria", json=PATIENT).json()  # patient is 54
    assert "NCT00000003" in body["filters"]["excluded_trials"]
    assert [t["nct_id"] for t in body["trials"]] == ["NCT00000001"]


def test_missing_trial_embeddings_table_falls_back_to_criteria(client):
    import trials_api
    with trials_api.get_connection() as conn:
        conn.execute("drop table trial_embeddings")
    r = client.post("/patients/criteria", json=PATIENT)
    assert r.status_code == 200
    assert r.json()["trials"] == [] and len(r.json()["criteria"]) == 3


def test_match_merges_both_searches_and_gives_rerank_the_summary(profiles, monkeypatch):
    # full match() w the gemini steps faked: the profile-only trial reaches the rerank, w its
    # summary, and the rerank can put it first
    import matching_api
    import trials_api
    with trials_api.get_connection() as conn:
        conn.execute("update trials set brief_summary = 'GnRHa to protect ovaries during chemo', "
                     "conditions = '{TNBC}' where nct_id = 'NCT00000003'")
    seen = {}

    def fake_rerank(patient, retrieved, trial_info, found_by):
        seen["view"] = matching_api.rerank_view(retrieved, trial_info, found_by)
        return {"NCT00000003": {"relevance": 95, "reason": "r"}, "NCT00000001": {"relevance": 40, "reason": "r"}}

    monkeypatch.setattr(matching_api, "rerank", fake_rerank)
    monkeypatch.setattr(matching_api, "judge_trial", lambda p, t, c: [])
    monkeypatch.setattr(matching_api, "pick_best", lambda p, trials: matching_api.BestTrial(
        best_nct_id=trials[0]["nct_id"], reasoning="r",
        ranking=[matching_api.RankedTrial(nct_id=t["nct_id"], summary="s") for t in trials]))
    monkeypatch.setattr(matching_api, "confirm", lambda p, trials: {"nct_id": trials[0]["nct_id"],
                                                                     "decision": "needs_review", "tried": []})

    body = profiles.post("/patients/match?k=3", json=PATIENT).json()
    view = {t["nct_id"]: t for t in seen["view"]}
    assert view["NCT00000003"]["found_by"] == "summary"
    assert view["NCT00000003"]["summary"] == "GnRHa to protect ovaries during chemo"
    assert view["NCT00000001"]["found_by"] == "criteria+summary"
    assert [t["nct_id"] for t in body["rerank"]["trials"]] == ["NCT00000003", "NCT00000001"]
    trial3 = next(t for t in body["trials"] if t["nct_id"] == "NCT00000003")
    assert trial3["semantic"]["profile_rank"] == 1 and trial3["semantic"]["found_by"] == "summary"
    assert [t["nct_id"] for t in body["retrieval"]["trials"]] == ["NCT00000003", "NCT00000001"]
