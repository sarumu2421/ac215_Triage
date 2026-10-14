# llm_parse.py - use qwen to turn each criterion into structured json
# (types + list of separate checks), saved to the llm_criteria table
# reads criteria already loaded by load_db.py / main.py, so run one of those first
# run: uv run --group llm python llm_parse.py               -> every criterion not parsed yet
#      uv run --group llm python llm_parse.py NCT06234137   -> just that trial
import json
import re
import sys
from datetime import datetime, timezone

from load_db import apply_schema, get_connection

PROMPT_VERSION = "v2"  # bump whenever SYSTEM_PROMPT changes
# v2: no section in input (model confused "exclusion" w negation), every type
# defined, demographic narrowed, ranges count as thresholds, examples w no types + demographic
TYPES = {"negation", "temporal", "numeric", "demographic", "administrative"}
ITEM_KEYS = {"concept", "negated", "threshold", "time_window"}

SYSTEM_PROMPT = """you extract structured data from one clinical trial eligibility criterion.
reply with only json, no other text, in this shape:
{"types": [...], "items": [{"concept": ..., "negated": ..., "threshold": ..., "time_window": ...}]}

types - pick only the ones that apply, can be empty:
- "negation": the text itself has a negating word like no, not, without, never, except, excluding
- "temporal": the text has a time window or history, like within 4 weeks, prior to, history of
- "numeric": the text has a number cutoff or range, like >= 60%, 18-75 years, < 1.5 x ULN
- "demographic": age/age range, sex, pregnancy, breastfeeding, and/or menopausal status
- "administrative": consent, language, compliance, devices, other trial participation
judge the words of the criterion only - a criterion is not negation just because it
describes something that would exclude a patient

items: one entry per separate check in the criterion
- concept: what is being checked, short
- negated: true only if the text itself negates it ("no prior chemotherapy"), else false
- threshold: number cutoff or range as written (">= 60%", "18-75 years"), else null
- time_window: time limit as written ("within 4 weeks before enrollment"), else null

example 1:
criterion: No chemotherapy within 6 months; LVEF >= 50%
{"types": ["negation", "temporal", "numeric"], "items": [
 {"concept": "chemotherapy", "negated": true, "threshold": null, "time_window": "within 6 months"},
 {"concept": "LVEF", "negated": false, "threshold": ">= 50%", "time_window": null}]}

example 2:
criterion: Known HIV infection
{"types": [], "items": [{"concept": "HIV infection", "negated": false, "threshold": null, "time_window": null}]}

example 3:
criterion: Women aged 20-65 years
{"types": ["demographic", "numeric"], "items": [
 {"concept": "female sex", "negated": false, "threshold": null, "time_window": null},
 {"concept": "age", "negated": false, "threshold": "20-65 years", "time_window": null}]}
"""


def parse_output(raw):
    # returns the parsed dict if the model followed our format, else None
    # small models sometimes wrap json in ```json fences or add text around it -
    # so grab from the first { to the last }
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None

    # check it has the exact shape we asked for
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("types"), list) or not isinstance(data.get("items"), list):
        return None
    if not set(data["types"]) <= TYPES:  # only allowed type names
        return None
    for item in data["items"]:
        if not isinstance(item, dict) or set(item) != ITEM_KEYS:
            return None
    return data


def parse_criterion(tok, model, device, text):
    # imported here (not at top) so tests + the docker image work w/o torch installed
    from try_qwen import ask

    # no section on purpose - types/negated are about the criterion's own words
    # (section is already stored in the criteria table)
    prompt = f"criterion: {text}"
    raw = ask(tok, model, device, prompt, system=SYSTEM_PROMPT, max_new_tokens=400)
    return raw, parse_output(raw)


def criteria_to_parse(conn, model_name, nct_id=None):
    # criteria loaded by load_db.py that have no llm result yet for this model +
    # prompt version, or whose text changed since they were parsed (stale).
    # this is also the cache: anything already parsed w the same text is skipped
    query = """
        select c.criterion_id, c.section, c.text from criteria c
        left join llm_criteria l on l.criterion_id = c.criterion_id
            and l.model = %s and l.prompt_version = %s
        where (l.criterion_id is null or l.text <> c.text)
    """
    params = [model_name, PROMPT_VERSION]
    if nct_id:
        query += " and c.nct_id = %s"
        params.append(nct_id)
    return conn.execute(query + " order by c.nct_id, c.position", params).fetchall()


def save_result(conn, criterion_id, model_name, text, raw, data):
    conn.execute(
        """
        insert into llm_criteria (criterion_id, model, prompt_version, text, types,
                                  items, raw_output, valid_json, created_at)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict (criterion_id, model, prompt_version) do update set
            text = excluded.text, types = excluded.types, items = excluded.items,
            raw_output = excluded.raw_output, valid_json = excluded.valid_json,
            created_at = excluded.created_at
        """,
        (criterion_id, model_name, PROMPT_VERSION, text,
         data["types"] if data else None,
         json.dumps(data["items"]) if data else None,
         raw, data is not None, datetime.now(timezone.utc)),
    )
    conn.commit()  # save each row right away, so a crash mid-trial keeps finished work


if __name__ == "__main__":
    from try_qwen import MODEL_NAME, load_model

    nct_id = sys.argv[1] if len(sys.argv) > 1 else None  # None -> all loaded trials

    n_valid = 0
    with get_connection() as conn:
        apply_schema(conn)
        conn.commit()  # keep the schema even if we exit early below
        todo = criteria_to_parse(conn, MODEL_NAME, nct_id)
        scope = nct_id or "all loaded trials"
        if not todo:
            # nothing new - also hit if the trial was never loaded (run load_db.py / main.py first)
            print(f"nothing to parse for {scope} (already parsed, or not loaded yet)")
            sys.exit(0)

        # only load the model (~3gb, a few seconds) once we know there's work to do
        tok, model, device = load_model()
        print(f"parsing {len(todo)} criteria from {scope} w {MODEL_NAME} on {device}")

        for c in todo:
            raw, data = parse_criterion(tok, model, device, c["text"])
            save_result(conn, c["criterion_id"], MODEL_NAME, c["text"], raw, data)
            n_valid += data is not None
            print(f"\n[{c['criterion_id']}] {c['text'][:100]}")
            print(f"  -> {json.dumps(data) if data else 'INVALID: ' + raw[:200]}")

    print(f"\nparsed {len(todo)}, valid json {n_valid}/{len(todo)}")
