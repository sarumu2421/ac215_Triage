import os

import psycopg
from fastapi import APIRouter, HTTPException
from psycopg.rows import dict_row

router = APIRouter()


def get_connection():
    # own copy of ingester/load_db.py's get_connection() - can't import across
    # containers (api and ingester are separate docker build contexts, each
    # with its own isolated files), so each side keeps its own copy. same
    # env var names as ingester AND as the existing app.py in this folder
    return psycopg.connect(
        host=os.environ.get("DB_HOST", "cloud-postgres"),
        port=os.environ.get("DB_PORT", "5432"),
        user=os.environ.get("DB_USER", "postgres"),
        password=os.environ.get("DB_PASSWORD", ""),
        dbname=os.environ.get("DB_NAME", "trials"),
        row_factory=dict_row,
    )


@router.get("/trials")
def list_trials():
    # connects to interface 2 (Candidate Trials) screen
    # list of trials retrieved for patient, tagged with eligibility tier
    with get_connection() as conn:
        return conn.execute(
            "select nct_id, brief_title, overall_status, eligibility_tier "
            "from trials order by nct_id"
        ).fetchall()


@router.get("/trials/{nct_id}")
def get_trial(nct_id: str):
    # when users click into each trial, they'll see breakdown of each
    # criterion for a trial (tpye, extracted fact, pass/fail/review reasoning)
    # clikc into one row from candidate trials list to look at trial in detail
    with get_connection() as conn:
        trial = conn.execute(
            "select * from trials where nct_id = %s", (nct_id,)
        ).fetchone()
        if trial is None:
            raise HTTPException(status_code=404, detail=f"{nct_id} not found")

        trial["criteria"] = conn.execute(
            "select section, position, text, tags from criteria "
            "where nct_id = %s order by position",
            (nct_id,),
        ).fetchall()

    return trial
