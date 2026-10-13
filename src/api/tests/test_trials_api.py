import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres, no docker needed

# this test is about the ENDPOINTS, not the ingestion pipeline, so it inserts a
# fake trial directly rather than depending on a live CT.gov call via load_db


@pytest.fixture
def client(tmp_path):
    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"

    import app  # imported here, after env vars are set
    import trials_api

    # schema.sql lives in the ingester folder, not here - that's fine for a
    # local test (same repo), and matches reality: in the real deployment the
    # ingester container applies the schema before the api ever starts
    schema_path = os.path.join(os.path.dirname(__file__), "..", "..", "ingester", "schema.sql")
    with trials_api.get_connection() as conn:
        with open(schema_path) as f:
            conn.execute(f.read())
        conn.execute(
            "insert into trials (nct_id, brief_title, overall_status, phase) values (%s, %s, %s, %s)",
            ("NCT00000001", "Fake Trial For Testing", "RECRUITING", ["PHASE2"]),
        )
        # 3 criteria: one w a current llm result, one never parsed, one whose llm
        # result is stale (parsed back when its text was different)
        for i, (text, tags) in enumerate([
            ("age > 18", ["numeric"]),
            ("Known HIV infection", []),
            ("No prior chemotherapy", ["negation"]),
        ]):
            conn.execute(
                "insert into criteria (criterion_id, nct_id, section, position, text, tags) "
                "values (%s, %s, %s, %s, %s, %s)",
                (f"NCT00000001-inclusion-{i}", "NCT00000001", "inclusion", i, text, tags),
            )
        llm_insert = (
            "insert into llm_criteria (criterion_id, model, prompt_version, text, types, items, valid_json) "
            "values (%s, %s, %s, %s, %s, %s, true)"
        )
        conn.execute(llm_insert, (
            "NCT00000001-inclusion-0", trials_api.LLM_MODEL, trials_api.LLM_PROMPT_VERSION,
            "age > 18", ["numeric"],
            '[{"concept": "age", "negated": false, "threshold": "> 18", "time_window": null}]',
        ))
        conn.execute(llm_insert, (
            "NCT00000001-inclusion-2", trials_api.LLM_MODEL, trials_api.LLM_PROMPT_VERSION,
            "No prior chemo (old wording)", ["negation"], "[]",
        ))

    from fastapi.testclient import TestClient

    return TestClient(app.app)


def test_list_trials(client):
    response = client.get("/trials")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["nct_id"] == "NCT00000001"
    assert data[0]["phase"] == ["PHASE2"]
    assert data[0]["n_criteria"] == 3  # "3 eligibility criteria checked"


def test_get_trial_detail(client):
    response = client.get("/trials/NCT00000001")
    assert response.status_code == 200
    data = response.json()
    assert data["brief_title"] == "Fake Trial For Testing"
    assert data["phase"] == ["PHASE2"]
    assert len(data["criteria"]) == 3
    assert data["criteria"][0]["tags"] == ["numeric"]


def test_get_trial_includes_llm_results(client):
    criteria = client.get("/trials/NCT00000001").json()["criteria"]
    # parsed by qwen -> llm fields filled in
    assert criteria[0]["llm_types"] == ["numeric"]
    assert criteria[0]["llm_items"][0]["threshold"] == "> 18"
    # never parsed -> still returned, w empty llm fields (not missing, not an error)
    assert criteria[1]["text"] == "Known HIV infection"
    assert criteria[1]["llm_types"] == []
    assert criteria[1]["llm_items"] == []
    # parsed when the text was different -> stale result hidden
    assert criteria[2]["llm_types"] == []
    assert criteria[2]["llm_items"] == []


def test_get_trial_404(client):
    response = client.get("/trials/NCTDOESNOTEXIST")
    assert response.status_code == 404
