import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import eval_matching as ev
import pytest

POOL = ["NCT1", "NCT2", "NCT3", "NCT4"]


def response(retrieved, ranking, tiers, final, decision, tried):
    # the parts of a GET /patients/{id}/match response that score() reads
    return {
        "retrieval": {"criteria": [{"nct_id": n} for n in retrieved]},
        "trials": [{"nct_id": n, "llm": {"tier": tiers.get(n, "needs_review")}} for n in ranking],
        "match": {"nct_id": final, "decision": decision,
                  "tried": [{"nct_id": n, "decision": d} for n, d in tried.items()]},
        "timings_s": {"retrieve": 1.0, "confirmation": 2.0},
    }


def test_score_reports_expected_trials_the_filter_removed():
    resp = response(["NCT3"], ["NCT3"], {}, None, "no_match", {})
    resp["retrieval"]["filters"] = {"excluded_trials": {"NCT1": "age 54 outside required 60", "NCT9": "x"}}
    r = ev.score(["NCT1", "NCT2"], POOL, resp)
    assert r["filtered_out_expected"] == {"NCT1": "age 54 outside required 60"}
    assert r["n_filtered_out"] == 2


def test_load_answer_key(tmp_path):
    path = tmp_path / "m.txt"
    path.write_text("# header\n# trial pool: NCT1, NCT2\n"
                    "V001\tnone\tyes\tno fit\nV002\tNCT1,NCT2\tno\tHER2+\n")
    pool, key = ev.load_answer_key(str(path))
    assert pool == ["NCT1", "NCT2"]
    assert key["V001"] == {"expected": [], "verified": True, "summary": "no fit"}
    assert key["V002"]["expected"] == ["NCT1", "NCT2"] and not key["V002"]["verified"]


def test_score_right_match():
    r = ev.score(["NCT1", "NCT2"], POOL, response(
        retrieved=["NCT1", "NCT1", "NCT3", "NCT9"], ranking=["NCT3", "NCT1", "NCT9"],
        tiers={"NCT1": "likely_eligible", "NCT3": "likely_excluded"},
        final="NCT1", decision="confirmed", tried={"NCT1": "confirmed", "NCT3": "not_confirmed"}))
    assert r["retrieval_recall"] == 0.5  # NCT2 never retrieved
    assert r["candidate_recall"] == 0.5
    assert r["inclusion_kept"] == 1.0
    assert r["first_expected_rank"] == 2 and r["reciprocal_rank"] == 0.5 and r["top3_hit"]
    assert r["final_correct"] is True
    assert r["top3_match"] is True
    assert r["false_positives"] == []
    assert r["retrieved_pool_trials"] == ["NCT1", "NCT3"]  # NCT9 isn't in the pool


def test_score_wrong_match_and_false_positive():
    r = ev.score(["NCT1"], POOL, response(
        retrieved=["NCT3"], ranking=["NCT3", "NCT4"], tiers={}, final="NCT3", decision="needs_review",
        tried={"NCT3": "needs_review", "NCT4": "not_confirmed"}))
    assert r["retrieval_recall"] == 0 and r["candidate_recall"] == 0
    assert r["inclusion_kept"] is None  # nothing expected reached step 3
    assert r["reciprocal_rank"] == 0.0 and not r["top3_hit"]
    assert r["final_correct"] is False
    assert r["top3_match"] is False
    assert r["false_positives"] == ["NCT3"]


def test_top3_match_counts_2nd_and_3rd_pick_but_not_rejected():
    # right trial 2nd -> counts even though the final pick is someone else
    second = ev.score(["NCT2"], POOL, response(
        ["NCT1", "NCT2"], ["NCT9", "NCT2"], {}, "NCT9", "confirmed",
        {"NCT9": "confirmed", "NCT2": "needs_review"}))
    assert second["top3_match"] is True and second["final_correct"] is None
    # step 5 rejected the right trial -> doesn't count
    rejected = ev.score(["NCT2"], POOL, response(
        ["NCT2"], ["NCT9", "NCT2"], {}, "NCT9", "needs_review",
        {"NCT9": "needs_review", "NCT2": "not_confirmed"}))
    assert rejected["top3_match"] is False


def test_score_outside_pool_is_unscored():
    r = ev.score(["NCT1"], POOL, response(["NCT9"], ["NCT9"], {}, "NCT9", "confirmed", {"NCT9": "confirmed"}))
    assert r["final_correct"] is None and r["final_in_pool"] is False
    assert r["false_positives"] == []  # NCT9 isn't in the pool, so not a known false positive


def test_score_no_match_patient():
    right = ev.score([], POOL, response(["NCT1"], ["NCT1"], {}, None, "no_match", {"NCT1": "not_confirmed"}))
    wrong = ev.score([], POOL, response(["NCT1"], ["NCT1"], {}, "NCT1", "confirmed", {"NCT1": "confirmed"}))
    assert right["final_correct"] is True
    assert wrong["final_correct"] is False and wrong["false_positives"] == ["NCT1"]
    assert "retrieval_recall" not in right  # recall metrics only for patients w targets


def test_summarize():
    rows = [
        {"patient_id": "V001", "expected": [], **ev.score([], POOL, response([], [], {}, None, "no_match", {}))},
        {"patient_id": "V002", "expected": ["NCT1"], **ev.score(["NCT1"], POOL, response(
            ["NCT1"], ["NCT1"], {}, "NCT1", "confirmed", {"NCT1": "confirmed"}))},
        {"patient_id": "V003", "expected": ["NCT2"], **ev.score(["NCT2"], POOL, response(
            [], ["NCT3"], {}, "NCT3", "confirmed", {"NCT3": "confirmed"}))},
        {"patient_id": "V004", "expected": ["NCT2"], "error": "502: boom"},
    ]
    s = ev.summarize(rows)
    assert s["patients"] == 4 and s["errors"] == 1
    assert s["retrieval_recall"] == 0.5 and s["mrr"] == 0.5
    assert s["final_accuracy"] == 2 / 3  # V001 + V002 right, V003 wrong
    assert s["no_match_correct"] == 1 and s["no_match_total"] == 1
    assert s["patients_w_false_positives"] == 1
    assert s["mean_seconds"] == 3.0


def test_profile_search_counts_as_retrieved_and_is_reported_separately():
    resp = response(["NCT1"], ["NCT1", "NCT2"], {}, "NCT2", "confirmed", {"NCT2": "confirmed"})
    resp["retrieval"]["trials"] = [{"nct_id": "NCT2"}, {"nct_id": "NCT9"}]
    r = ev.score(["NCT1", "NCT2"], POOL, resp)
    assert r["retrieval_recall"] == 1.0
    assert r["criteria_search_recall"] == 0.5 and r["profile_search_recall"] == 0.5
    assert r["retrieved_by"] == {"criteria": ["NCT1"], "profile": ["NCT2"]}
    # no profile search in the response (off, or an old run) -> not scored
    assert ev.score(["NCT1"], POOL, response(["NCT1"], [], {}, None, "no_match", {}))["profile_search_recall"] is None


def test_markdown_report_has_each_patient_and_the_metrics(tmp_path):
    right = {"patient_id": "V002", "expected": ["NCT1"], "verified": True, "summary": "HER2+",
             **ev.score(["NCT1"], POOL, response(["NCT1"], ["NCT1"], {"NCT1": "likely_eligible"},
                                                  "NCT1", "confirmed", {"NCT1": "confirmed"}))}
    failed = {"patient_id": "V003", "expected": ["NCT2"], "verified": True, "summary": "x", "error": "500: boom"}
    path = tmp_path / "r.md"
    ev.write_markdown(str(path), "http://api", [right, failed], ev.summarize([right, failed]))
    md = path.read_text()
    assert "| V002 | NCT1 | NCT1 (confirmed) | ✅ right | 1 | 3 |" in md
    assert "| V003 | NCT2 | - | ❌ error | - | - |" in md
    assert "| final accuracy | 1.00 |" in md
    assert "<summary>V002 step by step</summary>" in md


def run_main(monkeypatch, tmp_path, final):
    # eval_matching.py V002 --fail-on-miss, w the api answering `final` for V002 (expects NCT1)
    key = tmp_path / "m.txt"
    key.write_text("# trial pool: NCT1, NCT2\nV002\tNCT1\tyes\tHER2+\n")
    monkeypatch.setattr(ev, "MATCHES_FILE", str(key))
    monkeypatch.setattr(ev, "RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(ev.load_answer_key, "__defaults__", (str(key),))
    monkeypatch.setattr(ev, "fetch_match", lambda api, pid, params: response(
        [final], [final], {}, final, "confirmed", {final: "confirmed"}))
    monkeypatch.setattr(sys, "argv", ["eval_matching.py", "V002", "--fail-on-miss"])
    ev.main()


def test_fail_on_miss_passes_on_the_expected_match(monkeypatch, tmp_path):
    run_main(monkeypatch, tmp_path, "NCT1")  # no SystemExit


def test_fail_on_miss_fails_on_a_wrong_or_outside_pool_match(monkeypatch, tmp_path):
    for final in ["NCT2", "NCT99"]:  # wrong pool trial, then one outside the pool (unscored)
        with pytest.raises(SystemExit):
            run_main(monkeypatch, tmp_path, final)
