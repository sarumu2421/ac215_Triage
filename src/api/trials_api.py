import os

import psycopg
from fastapi import APIRouter, HTTPException
from psycopg.rows import dict_row

router = APIRouter()

# which llm results the api serves - api can't import ingester/llm_parse.py
# (separate container), so set here. env vars let us switch models w/o code changes.
# default = the fine-tuned tags the full gcp run saved, same as rag_filters.TAG_MODEL /
# TAG_VERSION (matching). was base qwen v2 -> detail page showed empty tags locally
LLM_MODEL = os.environ.get("LLM_MODEL", "Qwen/Qwen2.5-1.5B-Instruct+lora_n1500")
LLM_PROMPT_VERSION = os.environ.get("LLM_PROMPT_VERSION", "v4")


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
    # n_criteria -> "12 eligibility criteria checked" on the card. left join so a
    # trial w no criteria still shows up (w 0)
    with get_connection() as conn:
        return conn.execute(
            "select t.nct_id, t.brief_title, t.overall_status, t.phase, t.eligibility_tier, "
            "count(c.criterion_id) as n_criteria "
            "from trials t left join criteria c using (nct_id) "
            "group by t.nct_id order by t.nct_id"
        ).fetchall()


@router.get("/trials/{nct_id}")
def get_trial(nct_id: str):
    # when users click into each trial, they'll see breakdown of each
    # criterion for a trial (type, extracted fact, pass/fail/review reasoning)
    # click into one row from candidate trials list to look at trial in detail
    with get_connection() as conn:
        trial = conn.execute(
            "select * from trials where nct_id = %s", (nct_id,)
        ).fetchone()
        if trial is None:
            raise HTTPException(status_code=404, detail=f"{nct_id} not found")

        # tags = keyword classifier, llm_types/llm_items = qwen (llm_parse.py).
        # left join so criteria w/o an llm result yet still come back, w empty
        # llm_types/llm_items. l.text = c.text hides stale results if text changed
        trial["criteria"] = conn.execute(
            "select c.section, c.position, c.text, c.tags, "
            "coalesce(l.types, '{}') as llm_types, coalesce(l.items, '[]') as llm_items "
            "from criteria c left join llm_criteria l on l.criterion_id = c.criterion_id "
            "and l.model = %s and l.prompt_version = %s and l.text = c.text "
            "where c.nct_id = %s order by c.position",
            (LLM_MODEL, LLM_PROMPT_VERSION, nct_id),
        ).fetchall()

    return trial
