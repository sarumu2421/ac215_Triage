from fetch_trials import fetch_trials
from load_db import apply_schema, get_connection, load_trial

CONDITION = "breast cancer"
STATUSES = ["RECRUITING", "NOT_YET_RECRUITING"]
MAX_RESULTS = 10


def main():
    # search CT.gov for candidate trials, then load each one by id
    trials = fetch_trials(CONDITION, STATUSES, max_results=MAX_RESULTS)
    nct_ids = [t["protocolSection"]["identificationModule"]["nctId"] for t in trials]
    print(f"fetched {len(nct_ids)} trials for '{CONDITION}'")

    with get_connection() as conn:
        apply_schema(conn)

    # one transaction per trial, so one bad trial doesn't roll back the rest
    for nct_id in nct_ids:
        with get_connection() as conn:
            n = load_trial(conn, nct_id)
        print(f"loaded {nct_id}: {n} criteria")


if __name__ == '__main__':
    main()
