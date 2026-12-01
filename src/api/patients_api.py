import uuid
from datetime import UTC, datetime

from auth import current_user
from fastapi import APIRouter, Body, Depends, HTTPException
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from trials_api import get_connection

router = APIRouter()

# who can see a patient: synthetic ones (owner_id null) are everyone's, saved ones only their owner's
VISIBLE = "(owner_id is null or owner_id = %s)"


def as_record(row):
    # the patient json the frontend works with (same shape as data/patients/chatgpt_patients.json,
    # so its toForm() works unchanged), plus: patient_id = the db id (U-... for saved ones),
    # label = the id the user typed, mine = saved by this user (editable) vs synthetic
    return {**row["record"], "patient_id": row["patient_id"], "label": row["label"],
            "mine": row["owner_id"] is not None}


def stored_patient(conn, patient_id, user):
    # a patient this user may see, or 404 - also when it exists but is someone else's, so ids
    # of other users' patients can't be probed. used by the /patients/{id}/... routes
    row = conn.execute(f"select record from patients where patient_id = %s and {VISIBLE}",
                       (patient_id, user)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"patient {patient_id} not found")
    return row["record"]


@router.get("/patients")
def list_patients(user: str = Depends(current_user)):
    # the Patient Profile dropdown: this user's saved patients (newest first), then the synthetic
    # ones (filled by the patients job, src/patients/load_patients.py)
    with get_connection() as conn:
        rows = conn.execute(
            f"select patient_id, owner_id, label, record from patients where {VISIBLE} "
            "order by owner_id is null, created_at desc nulls last, patient_id", (user,)).fetchall()
    return [as_record(r) for r in rows]


def save_values(patient):
    # the columns a saved patient fills. the queryable columns (age, her2, ...) stay empty: the
    # api and matching read the record, and the loader's column mapping lives in src/patients.
    # a Patient ID is required to save (matching w/o saving doesn't need one) - it's how the user
    # finds the patient again under My patients
    label = (patient.get("patient_id") or "").strip()
    if not label:
        raise HTTPException(status_code=422, detail="enter a Patient ID to save this patient")
    return {"label": label, "record": Jsonb({**patient, "patient_id": label}),
            "one_line_summary": patient.get("one_line_summary"), "loaded_at": datetime.now(UTC)}


def duplicate(label):
    # the unique index on (owner_id, lower(label)) in src/patients/schema.sql
    return HTTPException(status_code=409, detail=f"you already have a patient with ID {label} - load it "
                         "from My patients to update it, or use a different Patient ID")


@router.post("/patients", status_code=201)
def create_patient(patient: dict = Body(..., description="patient json from the form (toPatient())"),
                   user: str = Depends(current_user)):
    # save a new patient for this user. the id is generated, so two users (or one user twice)
    # typing the same patient ID can't overwrite each other
    patient_id = f"U-{uuid.uuid4().hex[:8]}"
    values = {"patient_id": patient_id, "source": "user", "owner_id": user,
              "created_at": datetime.now(UTC), **save_values(patient)}
    try:
        with get_connection() as conn:
            row = conn.execute(
                f"insert into patients ({', '.join(values)}) values ({', '.join(['%s'] * len(values))}) "
                "returning patient_id, owner_id, label, record", list(values.values())).fetchone()
    except UniqueViolation:
        raise duplicate(values["label"])
    return as_record(row)


@router.put("/patients/{patient_id}")
def update_patient(patient_id: str, patient: dict = Body(...), user: str = Depends(current_user)):
    # overwrite one of this user's saved patients. synthetic or someone else's -> 404
    values = save_values(patient)
    try:
        with get_connection() as conn:
            row = conn.execute(
                f"update patients set {', '.join(f'{c} = %s' for c in values)} "
                "where patient_id = %s and owner_id = %s returning patient_id, owner_id, label, record",
                [*values.values(), patient_id, user]).fetchone()
    except UniqueViolation:  # renamed to an ID another of their patients already has
        raise duplicate(values["label"])
    if row is None:
        raise HTTPException(status_code=404, detail=f"patient {patient_id} not found")
    return as_record(row)
