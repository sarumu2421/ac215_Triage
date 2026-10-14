from fetch_trials import fetch_trials
from load_db import apply_schema, get_connection, load_trial

CONDITION = "breast cancer"
STATUSES = ["RECRUITING", "NOT_YET_RECRUITING"]
MAX_RESULTS = 10


def main():
    # search CT.gov for candidate trials, then load each one directly
    # (search already returns full trial data, no need to re-fetch by id)
    trials = fetch_trials(CONDITION, STATUSES, max_results=MAX_RESULTS)
    print(f"fetched {len(trials)} trials for '{CONDITION}'")

    with get_connection() as conn:
        apply_schema(conn)

    # one transaction per trial, so one bad trial doesn't roll back the rest
    for trial in trials:
        with get_connection() as conn:
            n = load_trial(conn, trial)
        print(f"loaded {trial['protocolSection']['identificationModule']['nctId']}: {n} criteria")



if __name__ == '__main__':
    main()
