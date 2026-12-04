import os
import sys
import time
from datetime import UTC, datetime

import psycopg
from classify_criteria import classify
from fetch_trials import fetch_trial_by_id
from psycopg.rows import dict_row
from split_criteria import split_criteria


def get_connection(retries=3):
    # reads connection settings from env vars
    # for local testing, override w real env vars (DB_HOST=localhost etc)
    # row_factory=dict_row: rows come back as {"nct_id": ..., ...} instead of
    # plain tuples - doesn't affect load_trial below (it only inserts, never
    # reads rows back), but means callers can use row["nct_id"] not row[0]
    # retries: main.py opens 1 connection per trial (600+ in a row), and once in a while
    # the proxy -> cloud sql handshake gets reset (crashed a vertex job at trial 91) ->
    # wait + try again a couple times before giving up
    for attempt in range(1, retries + 1):
        try:
            return psycopg.connect(
                host=os.environ.get("DB_HOST", "cloud-postgres"),
                port=os.environ.get("DB_PORT", "5432"),
                user=os.environ.get("DB_USER", "postgres"),
                password=os.environ.get("DB_PASSWORD", ""),
                dbname=os.environ.get("DB_NAME", "trials"),
                row_factory=dict_row,
            )
        except psycopg.OperationalError as e:
            if attempt == retries:
                raise
            print(f"db connection failed (attempt {attempt}/{retries}), retrying in {2 * attempt}s: {e}")
            time.sleep(2 * attempt)


def apply_schema(conn, filename="schema.sql"):
    # schema.sql uses "create table IF NOT EXISTS": on a fresh database it creates tables
    # on a database that already has them it's silent
    # what lets us call this unconditionally in __main__ instead of
    # needing a separate manual "set up the database first" step.
    # filename: embed_criteria.py passes "embeddings_schema.sql" (needs pgvector)
    with open(os.path.join(os.path.dirname(__file__), filename)) as f:
        conn.execute(f.read())


def load_trial(conn, trial, snapshot_id=None):
    # takes trial json already fetched (by fetch_trials or fetch_trial_by_id)
    # instead of fetching it here - avoids a 2nd api call per trial
    # snapshot_id: data version the trial came from (main.py passes it when loading a
    # snapshot); None = fetched live, not from a versioned snapshot

    # json comes back nested under "protocolSection", split into named
    # modules - pull out just the pieces we actually store
    # (see fetch_trials.py FIELDS for full list of modules)
    ident = trial["protocolSection"]["identificationModule"]
    nct_id = ident["nctId"]
    status = trial["protocolSection"]["statusModule"]
    eligibility_text = trial["protocolSection"]["eligibilityModule"]["eligibilityCriteria"]
    # list like ["PHASE2"], missing for observational studies -> stored as null
    phase = trial["protocolSection"].get("designModule", {}).get("phases")
    # for the RAG trial profile; either can be missing on a trial -> null
    brief_summary = trial["protocolSection"].get("descriptionModule", {}).get("briefSummary")
    conditions = trial["protocolSection"].get("conditionsModule", {}).get("conditions")

    # run raw criteria text through own pipeline -
    # split_criteria.py breaks it into individual {section, text} criteria,
    # classify_criteria.py tags each one (negation/temporal/numeric/demographic)
    criteria = split_criteria(eligibility_text)
    for i, c in enumerate(criteria):
        # build deterministic id e.g. "NCT06234137-inclusion-3"
        # deterministic (not auto-increment number) means re-running on same trial
        # regenerates the SAME ids every time (makes update insert/delete safe)
        c["criterion_id"] = f"{nct_id}-{c['section']}-{i}"
        c["tags"] = classify(c["text"])

    # write the trial row.
    # the %s placeholders are NOT python string formatting
    # "on conflict (nct_id) do update set ..." is postgres's upsert syntax:
    # if a row with this nct_id already exists, update it instead of erroring.

    # "excluded" is a special name postgres gives to "the row we just tried to
    # insert" - so excluded.brief_title means "the brief_title value from THIS
    # call", as opposed to whatever was already stored from a previous run.

    # eligibility_tier is in neither the column list nor the update list -
    # leaving it out means postgres never touches it: fresh insert leaves it NULL,
    # update on existing row leaves whatever value was already there
    conn.execute(
        """
        insert into trials (nct_id, brief_title, overall_status, phase, brief_summary,
                            conditions, eligibility_text, snapshot_id, fetched_at)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict (nct_id) do update set
            brief_title = excluded.brief_title,
            overall_status = excluded.overall_status,
            phase = excluded.phase,
            brief_summary = excluded.brief_summary,
            conditions = excluded.conditions,
            eligibility_text = excluded.eligibility_text,
            snapshot_id = excluded.snapshot_id,
            fetched_at = excluded.fetched_at
        """,
        (nct_id, ident["briefTitle"], status["overallStatus"], phase, brief_summary,
         conditions, eligibility_text, snapshot_id, datetime.now(UTC)),
    )

    # write criteria rows
    # don't try to upsert criteria one by one - delete every existing criterion 
    # for this trial and insert fresh set from scratch since set of criteria can change
    # no stable "this criterion already existed, just update it" - delete-then-insert
    # cost: being slightly more wasteful than a true incremental update
    conn.execute("delete from criteria where nct_id = %s", (nct_id,))
    for i, c in enumerate(criteria):
        conn.execute(
            "insert into criteria (criterion_id, nct_id, section, position, text, tags) "
            "values (%s, %s, %s, %s, %s, %s)",
            (c["criterion_id"], nct_id, c["section"], i, c["text"], c["tags"]),
        )

    return len(criteria)


if __name__ == "__main__":
    # python load_db.py NCT06234137 -> load that one trial
    # python load_db.py -> default to a known trial, for quick testing
    nct_id = sys.argv[1] if len(sys.argv) > 1 else "NCT06234137"

    # "with get_connection() as conn:" transaction context manager:
    #   every conn.execute() call inside this block is part of ONE transaction.
    #   if anything inside raises (bad api response, sql error, process getting killed),
    #   python propagates exception out of "with" block, and psycopg rolls back instead of
    #   committing so never end up with trial row updated but old criteria already deleted.
    trial = fetch_trial_by_id(nct_id) # fetch first, then load
    with get_connection() as conn:
        apply_schema(conn)
        n = load_trial(conn, trial)


    print(f"loaded {nct_id}: {n} criteria")
