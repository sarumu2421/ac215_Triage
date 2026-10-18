import json
import os
from datetime import datetime, timezone

from fetch_trials import fetch_trials
from load_db import apply_schema, get_connection, load_trial
from snapshot_trials import SNAPSHOT_DIR, load_snapshot, snapshot_exists

CONDITION = "breast cancer"
STATUSES = ["RECRUITING", "NOT_YET_RECRUITING"]


def max_trials():
    # how many trials to load: MAX_TRIALS env var, default 10 for quick runs.
    # MAX_TRIALS=all loads every trial, e.g. docker compose run --rm -e MAX_TRIALS=all ingester
    value = os.environ.get("MAX_TRIALS", "10").strip().lower()
    return None if value == "all" else int(value)


def record_snapshot(conn, manifest):
    # one row per data version in the snapshots table (same facts as manifest.json), so the
    # db says which version its trials came from. re-loading the same version just updates loaded_at
    conn.execute(
        """
        insert into snapshots (snapshot_id, data_timestamp, api_version, query, n_trials, sha256, loaded_at)
        values (%s, %s, %s, %s, %s, %s, %s)
        on conflict (snapshot_id) do update set loaded_at = excluded.loaded_at
        """,
        (manifest["snapshot_id"], manifest["data_timestamp"], manifest["api_version"],
         json.dumps(manifest["query"]), manifest["n_trials"], manifest["sha256"],
         datetime.now(timezone.utc)),
    )


def main():
    limit = max_trials()  # None = all
    with get_connection() as conn:
        apply_schema(conn)

    if snapshot_exists():
        # load from the versioned snapshot (snapshot_trials.py, tracked by DVC) so the db
        # matches a known data version. trials are sorted by nct_id, so a limit gives the
        # same trials every run
        trials, manifest = load_snapshot()
        snapshot_id = manifest["snapshot_id"]
        with get_connection() as conn:
            record_snapshot(conn, manifest)
        print(f"loading snapshot {snapshot_id} ({manifest['n_trials']} trials, "
              f"CT.gov data from {manifest['data_timestamp']})")
    else:
        # no snapshot yet -> old behavior (live from CT.gov), so the pipeline still runs.
        # rows get snapshot_id = null = "not from a versioned snapshot"
        print(f"no snapshot in {SNAPSHOT_DIR} - fetching live from CT.gov "
              f"(run snapshot_trials.py, or dvc pull, to load a versioned snapshot)")
        trials, snapshot_id = fetch_trials(CONDITION, STATUSES, max_results=limit), None

    trials = trials[:limit]  # [:None] = all
    print(f"loading {len(trials)} trials (MAX_TRIALS={os.environ.get('MAX_TRIALS', '10')})")
    # one transaction per trial, so one bad trial doesn't roll back the rest
    total = 0
    for i, trial in enumerate(trials, 1):
        with get_connection() as conn:
            n = load_trial(conn, trial, snapshot_id)
        total += n
        print(f"[{i}/{len(trials)}] loaded {trial['protocolSection']['identificationModule']['nctId']}: {n} criteria")
    print(f"done: {len(trials)} trials, {total} criteria")


if __name__ == '__main__':
    main()
