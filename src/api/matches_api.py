# matches_api.py - match results a user saved from Candidate Trials ("Save results"), for their
# profile page. a saved result = the patient as it was matched + the full POST /patients/match
# response + the coordinator's review queue answers, so reopening it shows the same page instantly
# (no new gemini run). each result belongs to one of the user's own saved patients; like saved
# patients, other users' results are invisible (404, not 403)
import uuid
from datetime import UTC, datetime

from auth import current_user
from fastapi import APIRouter, Body, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel
from trials_api import get_connection

router = APIRouter()

COLUMNS = "m.match_id, m.patient_id, p.label, m.patient, m.result, m.answers, m.created_at, m.updated_at"


class SavedResultIn(BaseModel):
    patient_id: str           # one of the user's saved patients (U-...)
    patient: dict             # the patient json that was matched
    result: dict              # the POST /patients/match response
    answers: dict = {}        # review queue answers so far


def as_saved(row):
    return {**row, "created_at": row["created_at"].isoformat(), "updated_at": row["updated_at"].isoformat()}


def fetch_one(conn, match_id, user):
    row = conn.execute(
        f"select {COLUMNS} from saved_matches m join patients p using (patient_id) "
        "where m.match_id = %s and m.owner_id = %s", (match_id, user)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"saved result {match_id} not found")
    return as_saved(row)


@router.get("/matches")
def list_saved_results(user: str = Depends(current_user)):
    # the profile page: this user's saved results, most recently changed first
    with get_connection() as conn:
        rows = conn.execute(
            f"select {COLUMNS} from saved_matches m join patients p using (patient_id) "
            "where m.owner_id = %s order by m.updated_at desc", (user,)).fetchall()
    return [as_saved(r) for r in rows]


@router.post("/matches", status_code=201)
def save_result(body: SavedResultIn, user: str = Depends(current_user)):
    if "match" not in body.result or "trials" not in body.result:
        raise HTTPException(status_code=422, detail="result must be a POST /patients/match response")
    now = datetime.now(UTC)
    match_id = f"M-{uuid.uuid4().hex[:8]}"
    with get_connection() as conn:
        # results hang off a saved patient of this user's: synthetic, someone else's or unknown -> 404
        owned = conn.execute("select 1 from patients where patient_id = %s and owner_id = %s",
                             (body.patient_id, user)).fetchone()
        if owned is None:
            raise HTTPException(status_code=404, detail="save the patient first: "
                                f"{body.patient_id} is not one of your saved patients")
        conn.execute(
            "insert into saved_matches (match_id, owner_id, patient_id, patient, result, answers, created_at, "
            "updated_at) values (%s, %s, %s, %s, %s, %s, %s, %s)",
            (match_id, user, body.patient_id, Jsonb(body.patient), Jsonb(body.result), Jsonb(body.answers), now, now))
        return fetch_one(conn, match_id, user)


@router.put("/matches/{match_id}")
def update_saved_answers(match_id: str, answers: dict = Body(..., embed=True), user: str = Depends(current_user)):
    # after more review queue answers: "Update saved results" replaces the saved answers
    with get_connection() as conn:
        updated = conn.execute(
            "update saved_matches set answers = %s, updated_at = %s where match_id = %s and owner_id = %s",
            (Jsonb(answers), datetime.now(UTC), match_id, user)).rowcount
        if not updated:
            raise HTTPException(status_code=404, detail=f"saved result {match_id} not found")
        return fetch_one(conn, match_id, user)
