from fetch_trials import fetch_trials
from split_criteria import split_criteria


def check_trial(nct_id, eligibility_text):
    # sanity checks on one trial's split, returns a list of (nct_id, reason) flags
    flags = []

    if not eligibility_text:
        return [(nct_id, "no eligibility text at all")]

    criteria = split_criteria(eligibility_text)
    n_inclusion = sum(1 for c in criteria if c["section"] == "inclusion")
    n_exclusion = sum(1 for c in criteria if c["section"] == "exclusion")

    if n_inclusion == 0:
        flags.append((nct_id, "zero inclusion criteria"))
    if n_exclusion == 0 and "exclusion" in eligibility_text.lower():
        flags.append((nct_id, "mentions exclusion but got zero exclusion criteria"))
    if any(len(c["text"]) < 5 for c in criteria):
        flags.append((nct_id, "suspiciously short criterion text"))

    return flags


if __name__ == "__main__":
    n = 200
    trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"], max_results=n)

    all_flags = []
    for t in trials:
        nct_id = t["protocolSection"]["identificationModule"]["nctId"]
        text = t["protocolSection"]["eligibilityModule"].get("eligibilityCriteria", "")
        all_flags += check_trial(nct_id, text)

    print(f"checked {len(trials)} trials, {len(all_flags)} flags\n")
    for nct_id, reason in all_flags:
        print(f"{nct_id}: {reason}")
