import json
import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres, no docker needed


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

    # patients schema lives in src/patients - in the real deployment the patients
    # job applies it before anything reads the table
    schema_path = os.path.join(os.path.dirname(__file__), "..", "..", "patients", "schema.sql")
    with trials_api.get_connection() as conn:
        with open(schema_path) as f:
            conn.execute(f.read())
        # inserted out of order to check the endpoint sorts by patient_id
        for record in [
            {"patient_id": "P002", "age": 61, "HER2": "negative", "recent_labs": {"ANC_x10_9_per_L": 2.1}},
            {"patient_id": "P001", "age": 45, "HER2": "positive", "recent_labs": None},
        ]:
            conn.execute(
                "insert into patients (patient_id, age, record) values (%s, %s, %s)",
                (record["patient_id"], record["age"], json.dumps(record)),
            )

    from fastapi.testclient import TestClient

    return TestClient(app.app)


def test_list_patients(client):
    response = client.get("/patients")
    assert response.status_code == 200
    data = response.json()
    assert [p["patient_id"] for p in data] == ["P001", "P002"]
    # full original record comes back, nested fields and original key names intact
    assert data[1]["HER2"] == "negative"
    assert data[1]["recent_labs"] == {"ANC_x10_9_per_L": 2.1}
