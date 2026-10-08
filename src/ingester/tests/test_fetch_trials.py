import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fetch_trials import fetch_trial_by_id, fetch_trials  # noqa: E402

# these tests make REAL calls to clinicaltrials.gov - need internet access


def test_fetch_trials_returns_requested_count():
    trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"], max_results=3)
    assert len(trials) == 3
    for t in trials:
        assert t["protocolSection"]["identificationModule"]["nctId"].startswith("NCT")


def test_fetch_trial_by_id_returns_that_exact_trial():
    trial = fetch_trial_by_id("NCT06234137")
    assert trial["protocolSection"]["identificationModule"]["nctId"] == "NCT06234137"
    assert "eligibilityCriteria" in trial["protocolSection"]["eligibilityModule"]
