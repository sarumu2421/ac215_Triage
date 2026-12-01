import json
import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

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


# ---------- saved patients: each user sees the synthetic ones + only their own ----------

def test_saved_patients_are_listed_only_for_their_owner(client, as_user):
    as_user("alice")
    r = client.post("/patients", json={"patient_id": " S-1 ", "age": 50, "HER2": "positive"})
    assert r.status_code == 201
    saved = r.json()
    # generated id (can't collide), the typed id kept as the label, trimmed
    assert saved["patient_id"].startswith("U-") and saved["label"] == "S-1" and saved["mine"] is True
    assert saved["age"] == 50

    # alice: her patient first, then the synthetic ones (not editable)
    listed = client.get("/patients").json()
    assert [p["patient_id"] for p in listed] == [saved["patient_id"], "P001", "P002"]
    assert [p["mine"] for p in listed] == [True, False, False]

    as_user("bob")
    assert [p["patient_id"] for p in client.get("/patients").json()] == ["P001", "P002"]


def test_saving_needs_a_patient_id(client, as_user):
    as_user("alice")
    for body in [{"age": 50}, {"patient_id": "   ", "age": 50}, {"patient_id": None}]:
        r = client.post("/patients", json=body)
        assert r.status_code == 422 and r.json()["detail"] == "enter a Patient ID to save this patient"


def test_same_patient_id_twice_is_a_conflict_but_only_per_user(client, as_user):
    as_user("alice")
    assert client.post("/patients", json={"patient_id": "S-1"}).status_code == 201
    dup = client.post("/patients", json={"patient_id": "s-1"})  # not case-sensitive
    assert dup.status_code == 409 and "already have a patient with ID s-1" in dup.json()["detail"]
    as_user("bob")
    assert client.post("/patients", json={"patient_id": "S-1"}).status_code == 201


def test_owner_can_update_their_patient(client, as_user):
    as_user("alice")
    pid = client.post("/patients", json={"patient_id": "S-1", "age": 50}).json()["patient_id"]
    r = client.put(f"/patients/{pid}", json={"patient_id": "S-1b", "age": 51})
    assert r.status_code == 200 and r.json()["label"] == "S-1b" and r.json()["age"] == 51
    assert client.get("/patients").json()[0]["age"] == 51


def test_update_can_not_reach_other_users_or_synthetic_patients(client, as_user):
    as_user("alice")
    pid = client.post("/patients", json={"patient_id": "S-1"}).json()["patient_id"]
    client.post("/patients", json={"patient_id": "S-2"})
    # renaming onto another of her own ids -> conflict
    assert client.put(f"/patients/{pid}", json={"patient_id": "S-2"}).status_code == 409
    # synthetic patients are read-only
    assert client.put("/patients/P001", json={"patient_id": "P001"}).status_code == 404
    as_user("bob")
    assert client.put(f"/patients/{pid}", json={"patient_id": "mine now"}).status_code == 404


def test_stored_patient_routes_hide_other_users_patients(client, as_user):
    import patients_api
    import trials_api
    as_user("alice")
    pid = client.post("/patients", json={"patient_id": "S-1", "age": 50}).json()["patient_id"]
    with trials_api.get_connection() as conn:
        assert patients_api.stored_patient(conn, pid, "alice")["age"] == 50
        assert patients_api.stored_patient(conn, "P001", "bob")["patient_id"] == "P001"  # synthetic: anyone
    # bob gets a 404 for alice's patient - the same as for one that doesn't exist, so ids can't be probed
    as_user("bob")
    for path in [f"/patients/{pid}/match", f"/patients/{pid}/criteria"]:
        r = client.get(path)
        assert r.status_code == 404 and r.json()["detail"] == f"patient {pid} not found"
