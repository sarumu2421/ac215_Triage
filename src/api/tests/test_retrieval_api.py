import json
import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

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
    assert body["patient_id"] == "P001" and body["k"] == 30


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
