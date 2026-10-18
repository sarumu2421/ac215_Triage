# load_patients.py - load the generated synthetic patients (chatgpt_patients.json)
# into the patients table. safe to re-run: same patient_id -> row is updated, not duplicated
# run: python load_patients.py                     -> data/patients/chatgpt_patients.json (DVC)
#      python load_patients.py other_patients.json -> a different file, same format
import json
import os
import sys
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

# versioned w DVC (`dvc pull` fetches it): repo-root data/patients when run locally;
# set PATIENTS_FILE to wherever ./data is mounted in docker
DEFAULT_FILE = os.environ.get(
    "PATIENTS_FILE",
    os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "patients",
                                  "chatgpt_patients.json")),
)

# json key in the generated file -> column in the patients table
# (keys not listed here still end up in the "record" column)
COLUMNS = {
    "age": "age",
    "sex": "sex",
    "diagnosis_date": "diagnosis_date",
    "histology": "histology",
    "stage": "stage",
    "TNM": "tnm",
    "ER": "er",
    "PR": "pr",
    "HER2": "her2",
    "Ki-67_percent": "ki67_percent",
    "germline_BRCA1_2_status": "germline_brca",
    "menopausal_status": "menopausal_status",
    "ECOG_performance_status": "ecog",
    "LVEF_percent": "lvef_percent",
    "brain_CNS_metastases": "brain_cns_metastases",
    "metastatic_sites": "metastatic_sites",
    "treatment_history": "treatment_history",
    "surgeries": "surgeries",
    "radiation": "radiation",
    "recent_labs": "recent_labs",
    "comorbidities": "comorbidities",
    "current_medications": "current_medications",
    "pregnancy_contraception_status": "pregnancy_contraception_status",
    "missing_fields": "missing_fields",
    "one_line_summary": "one_line_summary",
}
# columns stored as jsonb - their values have to be wrapped in Jsonb() for psycopg
JSON_COLUMNS = {"brain_cns_metastases", "metastatic_sites", "treatment_history",
                "surgeries", "radiation", "recent_labs"}


def get_connection():
    # own copy of ingester/load_db.py's get_connection() - can't import across
    # containers. reads the same env vars (DB_HOST=cloud-postgres in compose)
    return psycopg.connect(
        host=os.environ.get("DB_HOST", "cloud-postgres"),
        port=os.environ.get("DB_PORT", "5432"),
        user=os.environ.get("DB_USER", "postgres"),
        password=os.environ.get("DB_PASSWORD", ""),
        dbname=os.environ.get("DB_NAME", "trials"),
        row_factory=dict_row,
    )


def apply_schema(conn):
    # "create table if not exists" -> safe to run every time
    with open(os.path.join(os.path.dirname(__file__), "schema.sql")) as f:
        conn.execute(f.read())


def load_patient(conn, patient, source):
    values = {"patient_id": patient["patient_id"], "source": source}
    for key, column in COLUMNS.items():
        value = patient.get(key)  # missing key -> null, so a sparser file still loads
        values[column] = Jsonb(value) if column in JSON_COLUMNS and value is not None else value
    values["record"] = Jsonb(patient)
    values["loaded_at"] = datetime.now(timezone.utc)

    # upsert: insert, or overwrite every column if this patient_id is already there
    columns = list(values)
    conn.execute(
        f"insert into patients ({', '.join(columns)}) "
        f"values ({', '.join(['%s'] * len(columns))}) "
        f"on conflict (patient_id) do update set "
        + ", ".join(f"{c} = excluded.{c}" for c in columns if c != "patient_id"),
        list(values.values()),
    )


def load_file(conn, path):
    with open(path) as f:
        patients = json.load(f)  # one json array of patient objects
    for patient in patients:
        load_patient(conn, patient, source=os.path.basename(path))
    return len(patients)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_FILE

    # one transaction for the whole file: either every patient loads or none do
    with get_connection() as conn:
        apply_schema(conn)
        n = load_file(conn, path)

    print(f"loaded {n} patients from {path}")
