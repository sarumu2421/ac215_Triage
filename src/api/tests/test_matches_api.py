# saved results (matches_api.py): a user saves a match result for one of their own saved patients,
# lists them on their profile, and updates the review answers. other users never see them
import os
from urllib.parse import parse_qs, urlparse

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

    import app
    import trials_api

    schema_path = os.path.join(os.path.dirname(__file__), "..", "..", "patients", "schema.sql")
    with trials_api.get_connection() as conn, open(schema_path) as f:
        conn.execute(f.read())
        conn.execute("insert into patients (patient_id, record) values ('P001', '{\"patient_id\": \"P001\"}')")

    from fastapi.testclient import TestClient

    return TestClient(app.app)


# the parts of a POST /patients/match response the frontend needs; stored as-is
RESULT = {"patient_id": "S-1", "match": {"nct_id": "NCT1", "decision": "needs_review", "tried": []},
          "trials": [{"nct_id": "NCT1", "criteria": []}]}


def saved_patient(client, label="S-1"):
    return client.post("/patients", json={"patient_id": label, "age": 50}).json()["patient_id"]


def save(client, patient_id, answers=None):
    return client.post("/matches", json={"patient_id": patient_id, "patient": {"patient_id": "S-1", "age": 50},
                                         "result": RESULT, "answers": answers or {}})


def test_save_and_list_own_results(client, as_user):
    as_user("alice")
    pid = saved_patient(client)
    r = save(client, pid, {"NCT1:2": "met"})
    assert r.status_code == 201
    saved = r.json()
    assert saved["match_id"].startswith("M-") and saved["patient_id"] == pid and saved["label"] == "S-1"
    assert saved["result"] == RESULT and saved["answers"] == {"NCT1:2": "met"}
    assert saved["created_at"] == saved["updated_at"]

    second = save(client, pid).json()
    # most recently changed first
    assert [m["match_id"] for m in client.get("/matches").json()] == [second["match_id"], saved["match_id"]]

    as_user("bob")
    assert client.get("/matches").json() == []


def test_results_need_one_of_your_saved_patients(client, as_user):
    as_user("alice")
    alices = saved_patient(client)
    # synthetic patient, unknown id, or someone else's -> 404 "save the patient first"
    for pid in ["P001", "U-nope"]:
        r = save(client, pid)
        assert r.status_code == 404 and r.json()["detail"].startswith("save the patient first")
    as_user("bob")
    assert save(client, alices).status_code == 404


def test_result_must_be_a_match_response(client, as_user):
    as_user("alice")
    pid = saved_patient(client)
    r = client.post("/matches", json={"patient_id": pid, "patient": {}, "result": {"trials": []}})
    assert r.status_code == 422


def test_owner_can_update_the_saved_answers(client, as_user):
    as_user("alice")
    mid = save(client, saved_patient(client)).json()["match_id"]
    r = client.put(f"/matches/{mid}", json={"answers": {"NCT1:2": "not_met"}})
    assert r.status_code == 200
    assert r.json()["answers"] == {"NCT1:2": "not_met"} and r.json()["updated_at"] >= r.json()["created_at"]

    as_user("bob")
    assert client.put(f"/matches/{mid}", json={"answers": {}}).status_code == 404
    assert client.put("/matches/M-missing", json={"answers": {}}).status_code == 404
