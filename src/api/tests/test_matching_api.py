import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

import matching_api  # noqa: E402
from matching_api import (  # noqa: E402
    Confirmation, CriterionVerdict, ExclusionVerdict, check_confirmation, semantic_scores, summarize_verdicts,
)

# no gemini calls in these tests: the logic around the model is tested w hand-made verdicts


def crit(cid, nct="NCT1"):
    return {"criterion_id": cid, "nct_id": nct, "position": 0, "text": f"text {cid}"}


def trial_with(n_met, n_not_met, n_unknown):
    return {"nct_id": "NCT1", "brief_title": "T",
            "llm": {"n_met": n_met, "n_not_met": n_not_met, "n_unknown": n_unknown}}


def confirmation(decision, *verdicts):
    return Confirmation(exclusion_verdicts=[ExclusionVerdict(criterion_id=c, verdict=v, reason="r")
                                            for c, v in verdicts],
                        decision=decision, clinical_reasoning="c", patient_explanation="p")


# ---------- step 2 ----------

def test_semantic_score_is_coverage_times_mean_similarity():
    retrieved = [{"nct_id": "A", "similarity": 0.8}, {"nct_id": "A", "similarity": 0.6},
                 {"nct_id": "B", "similarity": 0.9}]
    s = semantic_scores(retrieved, {"A": 4, "B": 10})
    assert s["A"]["score"] == pytest.approx((0.8 + 0.6) / 4)
    assert s["A"]["coverage"] == 0.5 and s["A"]["n_retrieved"] == 2
    # B has the single best criterion but most of its 10 criteria weren't retrieved
    assert s["B"]["score"] == pytest.approx(0.09) and s["A"]["score"] > s["B"]["score"]


# ---------- step 3 ----------

def test_tiers_from_verdicts():
    criteria = [crit("a"), crit("b")]
    v = lambda *vs: [CriterionVerdict(criterion_id=c, verdict=x, reason="r") for c, x in zip("ab", vs)]
    assert summarize_verdicts(criteria, v("met", "met"))[1]["tier"] == "likely_eligible"
    assert summarize_verdicts(criteria, v("met", "unknown"))[1]["tier"] == "needs_review"
    _, llm = summarize_verdicts(criteria, v("met", "not_met"))
    assert llm["tier"] == "likely_excluded" and llm["score"] == 0.5


def test_skipped_criterion_is_unknown_and_made_up_ids_ignored():
    judged, llm = summarize_verdicts(
        [crit("a"), crit("b")],
        [CriterionVerdict(criterion_id="a", verdict="met", reason="r"),
         CriterionVerdict(criterion_id="zzz", verdict="not_met", reason="r")],
    )
    assert [c["verdict"] for c in judged] == ["met", "unknown"]
    assert judged[1]["reason"] == "not judged by the model"
    assert llm == {"n_met": 1, "n_not_met": 0, "n_unknown": 1, "score": 0.5, "tier": "needs_review"}


# ---------- step 5 ----------

def test_confirmed_when_everything_checks_out():
    _, decision, overridden = check_confirmation(
        trial_with(3, 0, 0), [crit("x")], confirmation("confirmed", ("x", "does_not_apply")))
    assert decision == "confirmed" and not overridden


def test_exclusion_that_applies_overrides_a_soft_model_decision():
    judged, decision, overridden = check_confirmation(
        trial_with(3, 0, 0), [crit("x")], confirmation("confirmed", ("x", "applies")))
    assert decision == "not_confirmed" and overridden
    assert judged[0]["verdict"] == "applies"


def test_unknown_exclusion_means_needs_review():
    _, decision, _ = check_confirmation(trial_with(3, 0, 0), [crit("x")], confirmation("confirmed"))
    assert decision == "needs_review"  # model skipped x -> unknown


def test_no_met_inclusion_is_never_confirmed():
    # e.g. a trial whose only "criterion" is a heading -> nothing met, only unknown
    _, decision, _ = check_confirmation(trial_with(0, 0, 1), [], confirmation("needs_review"))
    assert decision == "not_confirmed"


def test_model_can_be_stricter_than_the_rules():
    _, decision, overridden = check_confirmation(trial_with(3, 0, 0), [], confirmation("not_confirmed"))
    assert decision == "not_confirmed" and not overridden


def fake_confirm_one(decisions):
    return lambda patient, trial: {"nct_id": trial["nct_id"], "brief_title": "T",
                                   "decision": decisions[trial["nct_id"]], "decision_overridden": False,
                                   "clinical_reasoning": "c", "patient_explanation": "p",
                                   "exclusion_criteria": []}


def test_confirm_returns_best_ranked_trial_that_isnt_rejected(monkeypatch):
    monkeypatch.setattr(matching_api, "confirm_one",
                        fake_confirm_one({"A": "not_confirmed", "B": "needs_review", "C": "confirmed"}))
    result = matching_api.confirm({}, [{"nct_id": n} for n in "ABC"])
    assert result["nct_id"] == "B"  # B ranks above C, and isn't rejected
    assert [t["decision"] for t in result["tried"]] == ["not_confirmed", "needs_review", "confirmed"]
    # every tried trial keeps its full result, not just the decision
    assert all(t["clinical_reasoning"] == "c" for t in result["tried"])


def test_confirm_all_rejected_is_no_match(monkeypatch):
    monkeypatch.setattr(matching_api, "confirm_one", fake_confirm_one({n: "not_confirmed" for n in "ABCD"}))
    result = matching_api.confirm({}, [{"nct_id": n} for n in "ABCD"])
    assert result["decision"] == "no_match" and result["nct_id"] is None
    assert result["patient_explanation"] == matching_api.NO_MATCH_EXPLANATION
    assert [r["nct_id"] for r in result["rejected"]] == ["A", "B", "C"]  # only MAX_CONFIRM_TRIES tried
