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
            "insert into trials (nct_id, brief_title, overall_status) values (%s, %s, %s)",
            ("NCT00000001", "Fake Trial For Testing", "RECRUITING"),
        )
        conn.execute(
            "insert into criteria (criterion_id, nct_id, section, position, text, tags) "
            "values (%s, %s, %s, %s, %s, %s)",
            ("NCT00000001-inclusion-0", "NCT00000001", "inclusion", 0, "age > 18", ["numeric"]),
        )

    from fastapi.testclient import TestClient

    return TestClient(app.app)


def test_list_trials(client):
    response = client.get("/trials")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["nct_id"] == "NCT00000001"


def test_get_trial_detail(client):
    response = client.get("/trials/NCT00000001")
    assert response.status_code == 200
    data = response.json()
    assert data["brief_title"] == "Fake Trial For Testing"
    assert len(data["criteria"]) == 1
    assert data["criteria"][0]["tags"] == ["numeric"]


def test_get_trial_404(client):
    response = client.get("/trials/NCTDOESNOTEXIST")
    assert response.status_code == 404
