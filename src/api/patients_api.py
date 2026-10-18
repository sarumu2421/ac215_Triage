from fastapi import APIRouter

from trials_api import get_connection

router = APIRouter()


@router.get("/patients")
def list_patients():
    # connects to interface 1 (Patient Profile) "load synthetic patient" dropdown.
    # returns the full original record (same shape as data/patients/chatgpt_patients.json)
    # so the frontend's toForm() works on it unchanged. table is filled by the
    # patients job (src/patients/load_patients.py)
    with get_connection() as conn:
        rows = conn.execute("select record from patients order by patient_id").fetchall()
    return [r["record"] for r in rows]
