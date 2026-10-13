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


def test_fetch_trials_paginates_past_1000():
    # api caps each page at 1000, so getting 1500 back means we followed nextPageToken
    trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"], max_results=1500)
    assert len(trials) == 1500
    ids = [t["protocolSection"]["identificationModule"]["nctId"] for t in trials]
    assert len(set(ids)) == 1500  # no trial repeated across pages


def test_fetch_trial_by_id_returns_that_exact_trial():
    trial = fetch_trial_by_id("NCT06234137")
    assert trial["protocolSection"]["identificationModule"]["nctId"] == "NCT06234137"
    assert "eligibilityCriteria" in trial["protocolSection"]["eligibilityModule"]
