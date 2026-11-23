import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

pgserver = pytest.importorskip("pgserver")  # throwaway local postgres, no docker needed

import load_patients

# first 3 patients of data/patients/chatgpt_patients.json (synthetic), copied here so the tests run
# w/o `dvc pull` - e.g. in ci, which doesn't have the dvc data
PATIENTS_FILE = os.path.join(os.path.dirname(__file__), "sample_patients.json")


@pytest.fixture
def conn(tmp_path):
    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"

    with load_patients.get_connection() as c:
        load_patients.apply_schema(c)
        yield c


def test_load_and_reload_is_idempotent(conn):
    n1 = load_patients.load_file(conn, PATIENTS_FILE)
    n2 = load_patients.load_file(conn, PATIENTS_FILE)
    assert n1 == n2 == 3

    n_rows = conn.execute("select count(*) from patients").fetchone()["count"]
    assert n_rows == 3  # not duplicated


def test_fields_land_in_the_right_columns(conn):
    load_patients.load_file(conn, PATIENTS_FILE)
    p = conn.execute("select * from patients where patient_id = 'P001'").fetchone()

    assert p["age"] == 54
    assert p["her2"] == "negative"
    assert p["ecog"] == 1
    assert str(p["diagnosis_date"]) == "2021-04-12"
    assert p["lvef_percent"] is None  # null in the file stays null
    assert p["treatment_history"][0]["line"] == 1  # jsonb comes back as python lists/dicts
    assert p["recent_labs"]["ANC_x10_9_per_L"] == 1.7
    assert "denosumab" in p["current_medications"]
    assert p["record"]["patient_id"] == "P001"  # full original record kept
    assert p["source"] == "sample_patients.json"  # source = the file's name


def test_missing_key_loads_as_null(conn):
    # a sparser patient (e.g. from a future file) shouldn't crash the loader
    load_patients.load_patient(conn, {"patient_id": "PX", "age": 40}, source="test")
    p = conn.execute("select * from patients where patient_id = 'PX'").fetchone()
    assert p["age"] == 40
    assert p["her2"] is None and p["recent_labs"] is None
