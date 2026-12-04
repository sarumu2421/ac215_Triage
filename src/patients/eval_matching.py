# eval_matching.py - score the matching pipeline (RAG retrieval + gemini steps) against the
# validation set's answer key (validation_matches.txt, from generate_validation_patients.py).
# calls the api's GET /patients/{id}/match for each patient - the same full pipeline the
# frontend runs - and checks every step against the trials the patient was built to match:
#   retrieval  - expected trials found by step 1: in the top-k retrieved criteria or the trial
#                profile search (title + summary); each search's recall is reported too
#   candidates - expected trials among the MAX_CANDIDATES sent to gemini (step 2)
#   inclusion  - expected candidates gemini's inclusion check didn't exclude (step 3)
#   ranking    - where the first expected trial ends up in the final ranking (step 4)
#   top-3      - one of the (up to 3) trials step 5 checked, and didn't reject, is expected -
#                what the app shows the user, so a right trial in 2nd or 3rd place counts
#   final      - the confirmed match (step 5) is one of the expected trials
# the no-match patient(s) count as right if the pipeline returns no match.
# a final match outside the 30-trial pool can't be scored (the patient wasn't built to fail
# those trials), so it's reported separately, not counted as wrong
# standard library only - runs w plain python, no venv:
#   python eval_matching.py                      -> every verified patient, api on localhost:8000
#   python eval_matching.py V002 V017            -> just these (prints each step in detail)
#   python eval_matching.py --api https://triage-api-....run.app   -> the cloud run api
#   python eval_matching.py --param demo_filter=true --label demo  -> any api query param
#   python eval_matching.py --rescore eval_runs/<run>.json  -> re-summarize a saved run (no api calls)
#   python eval_matching.py V005 --markdown report.md --fail-on-miss  -> ci's acceptance test:
#      a markdown report (github's job summary) + exit 1 unless every patient got an expected trial
#      (or, the no-match patient, no match) - a pick outside the pool counts as a miss here
#      (demo_filter, rerank, trial_search - see api/retrieval_api.py + matching_api.py)
# each run's results are saved to eval_runs/ (one json per run), so variants (chunking, k,
# model) can be compared later
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
MATCHES_FILE = os.path.join(HERE, "validation_matches.txt")
RUNS_DIR = os.path.join(HERE, "eval_runs")
# patients matched at once. each match makes ~15 gemini calls, so more than 2 at once
# tends to hit vertex's 429 rate limits
DEFAULT_PARALLEL = 2
TIMEOUT_S = 600  # one match can take a minute or more


def load_answer_key(path=MATCHES_FILE):
    # -> (trial pool, {patient_id: {"expected": [nct ids], "verified": bool, "summary": str}})
    pool, key = [], {}
    with open(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("# trial pool:"):
                pool = [n.strip() for n in line.split(":", 1)[1].split(",")]
            elif line and not line.startswith("#"):
                pid, matches, verified, summary = (line.split("\t") + [""] * 4)[:4]
                key[pid] = {"expected": [] if matches == "none" else matches.split(","),
                            "verified": verified == "yes", "summary": summary}
    return pool, key


def fetch_match(api, patient_id, params):
    query = urllib.parse.urlencode(params)
    url = f"{api.rstrip('/')}/patients/{patient_id}/match" + (f"?{query}" if query else "")
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as r:
        return json.load(r)


def score(expected, pool, response):
    # one patient's api response -> what each step got right. pure function, no api calls
    expected = set(expected)
    by_criteria = {c["nct_id"] for c in response["retrieval"]["criteria"]}
    by_profile = {t["nct_id"] for t in response["retrieval"].get("trials", [])}  # [] before trial search
    retrieved = by_criteria | by_profile
    ranking = [t["nct_id"] for t in response["trials"]]  # final order (step 4), = the candidates
    tiers = {t["nct_id"]: t["llm"]["tier"] for t in response["trials"]}
    match = response["match"]
    final = match["nct_id"]  # None when no trial passed step 5
    tried = {t["nct_id"]: t["decision"] for t in match.get("tried", [])}
    removed = response["retrieval"].get("filters", {}).get("excluded_trials", {})
    reranked = response.get("rerank", {}).get("trials", [])  # every retrieved trial, best first
    rerank_pos = {t["nct_id"]: (i, t["relevance"]) for i, t in enumerate(reranked, 1)}

    row = {
        "final": final,
        "final_decision": match["decision"],
        "final_in_pool": final in pool if final else None,
        "retrieved_pool_trials": sorted(retrieved & set(pool)),
        "retrieved_by": {"criteria": sorted(by_criteria & set(pool)), "profile": sorted(by_profile & set(pool))},
        "candidates": ranking,
        "tiers": {n: tiers[n] for n in ranking if n in pool},
        "tried": tried,
        "timings_s": response.get("timings_s", {}),
        # trials in the pool the patient was built to fail, but step 5 confirmed anyway
        "false_positives": sorted(n for n, d in tried.items()
                                  if n in pool and n not in expected and d != "not_confirmed"),
        # expected trials the demographic pre-filter removed before retrieval - should be none
        "filtered_out_expected": {n: removed[n] for n in sorted(expected) if n in removed},
        "n_filtered_out": len(removed),
        # step 2 rerank: (position, relevance 0-10) of each expected trial it scored
        "rerank_expected": {n: rerank_pos[n] for n in sorted(expected) if n in rerank_pos},
        "n_reranked": len(reranked),
    }
    if not expected:
        # no-match patient: right if nothing passed, unscorable if the pick is outside the pool
        row["final_correct"] = None if final and final not in pool else final is None
        return row

    in_candidates = expected & set(ranking)
    first_rank = next((i for i, n in enumerate(ranking, 1) if n in expected), None)
    row.update({
        "retrieval_recall": len(expected & retrieved) / len(expected),
        "criteria_search_recall": len(expected & by_criteria) / len(expected),
        "profile_search_recall": len(expected & by_profile) / len(expected) if by_profile else None,
        "candidate_recall": len(in_candidates) / len(expected),
        # of the expected trials that reached step 3, the share it didn't mark likely_excluded
        "inclusion_kept": (sum(tiers[n] != "likely_excluded" for n in in_candidates) / len(in_candidates)
                           if in_candidates else None),
        "first_expected_rank": first_rank,
        "reciprocal_rank": 1 / first_rank if first_rank else 0.0,
        "top3_hit": bool(first_rank and first_rank <= 3),
        "top3_match": top3_match(expected, tried),
        "final_correct": (True if final in expected else
                          None if final and final not in pool else False),
    })
    return row


def top3_match(expected, tried):
    # an expected trial among the ones step 5 checked (top MAX_CONFIRM_TRIES) and didn't reject
    return any(n in expected and d != "not_confirmed" for n, d in tried.items())


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def summarize(rows):
    ok = [r for r in rows if "error" not in r]
    with_targets = [r for r in ok if r["expected"]]
    no_match = [r for r in ok if not r["expected"]]
    final_scored = [r for r in ok if r["final_correct"] is not None]
    return {
        "patients": len(rows),
        "errors": len(rows) - len(ok),
        "retrieval_recall": mean(r["retrieval_recall"] for r in with_targets),
        # .get: runs from before the trial search don't have these
        "criteria_search_recall": mean(r.get("criteria_search_recall") for r in with_targets),
        "profile_search_recall": mean(r.get("profile_search_recall") for r in with_targets),
        "candidate_recall": mean(r["candidate_recall"] for r in with_targets),
        "inclusion_kept": mean(r["inclusion_kept"] for r in with_targets),
        "mrr": mean(r["reciprocal_rank"] for r in with_targets),
        "top3_hit_rate": mean(float(r["top3_hit"]) for r in with_targets),
        "top3_match_rate": mean(float(r["top3_match"]) for r in with_targets),
        "final_accuracy": mean(float(r["final_correct"]) for r in final_scored),
        "final_scored": len(final_scored),
        "final_outside_pool": sum(r["final_correct"] is None for r in ok),
        "no_match_correct": sum(r["final_correct"] is True for r in no_match),
        "no_match_total": len(no_match),
        "patients_w_false_positives": sum(bool(r["false_positives"]) for r in ok),
        "expected_filtered_out": sum(len(r["filtered_out_expected"]) for r in ok),
        "mean_trials_filtered_out": mean(r["n_filtered_out"] for r in ok),
        "mean_seconds": mean(sum(r["timings_s"].values()) for r in ok),
    }


def fmt(v):
    return "-" if v is None else f"{v:.2f}" if isinstance(v, float) else str(v)


def print_detail(r):
    print(f"\n{r['patient_id']}: {r['summary'][:110]}")
    print(f"  expected:   {', '.join(r['expected']) or 'none (should match no trial)'}")
    if "error" in r:
        print(f"  ERROR: {r['error']}")
        return
    print(f"  retrieved:  {', '.join(r['retrieved_pool_trials']) or '-'}  (pool trials in the top-k)")
    if r.get("retrieved_by", {}).get("profile"):
        print(f"    by criteria: {', '.join(r['retrieved_by']['criteria']) or '-'}"
              f" | by profile: {', '.join(r['retrieved_by']['profile'])}")
    if r.get("rerank_expected"):
        print("  rerank:     " + ", ".join(f"{n} placed {pos}/{r['n_reranked']} (relevance {rel})"
                                         for n, (pos, rel) in r["rerank_expected"].items()))
    marks = [f"{n}{'*' if n in r['expected'] else ''}" for n in r["candidates"]]
    print(f"  ranking:    {', '.join(marks)}  (* = expected)")
    print("  step 3:     " + ", ".join(f"{n}={t}" for n, t in r["tiers"].items()))
    print("  step 5:     " + ", ".join(f"{n}={d}" for n, d in r["tried"].items()))
    verdict = {True: "RIGHT", False: "WRONG", None: "outside the pool, can't score"}[r["final_correct"]]
    print(f"  final:      {r['final'] or 'no match'} ({r['final_decision']}) -> {verdict}")
    if r["filtered_out_expected"]:
        print("  REMOVED BY FILTER (expected!): " + ", ".join(f"{n} ({why})" for n, why in r["filtered_out_expected"].items()))
    if r["false_positives"]:
        print(f"  false positives (built to fail, but confirmed): {', '.join(r['false_positives'])}")


def print_summary(s):
    print("\n" + "=" * 60)
    print(f"{s['patients']} patients ({s['errors']} errors), {fmt(s['mean_seconds'])}s per match on average")
    print(f"  retrieval recall   {fmt(s['retrieval_recall'])}  expected trials found by either search")
    if s.get("profile_search_recall") is not None:
        print(f"    criteria search  {fmt(s['criteria_search_recall'])}  in the top-k retrieved criteria")
        print(f"    profile search   {fmt(s['profile_search_recall'])}  in the trial profile (title + summary) search")
    print(f"  candidate recall   {fmt(s['candidate_recall'])}  expected trials among the candidates sent to gemini")
    print(f"  inclusion kept     {fmt(s['inclusion_kept'])}  expected candidates step 3 didn't exclude")
    print(f"  MRR                {fmt(s['mrr'])}  1 / rank of the first expected trial in the final ranking")
    print(f"  top-3 hit rate     {fmt(s['top3_hit_rate'])}  an expected trial ranked in the top 3")
    print(f"  top-3 match rate   {fmt(s['top3_match_rate'])}  an expected trial among the 3 step 5 checked "
          f"and didn't reject")
    print(f"  final accuracy     {fmt(s['final_accuracy'])}  confirmed match is right ({s['final_scored']} scored, "
          f"{s['final_outside_pool']} outside the pool)")
    print(f"  no-match patients  {s['no_match_correct']}/{s['no_match_total']} correctly got no match")
    print(f"  false positives    {s['patients_w_false_positives']} patient(s) confirmed for a pool trial they were built to fail")
    if s["mean_trials_filtered_out"]:
        print(f"  demo filter        {fmt(s['mean_trials_filtered_out'])} trials removed per patient, "
              f"{s['expected_filtered_out']} of them expected (should be 0)")


def write_markdown(path, api, rows, s):
    # the run as markdown, for github's job summary (ci.yml's acceptance job)
    verdict = {True: "✅ right", False: "❌ wrong", None: "⚪ outside the pool, can't score"}
    out = [f"### Matching acceptance test: {len(rows)} patient(s) via `{api}`", "",
           "| patient | expected | confirmed match | result | first expected rank | seconds |",
           "|---|---|---|---|---|---|"]
    for r in rows:
        expected = ", ".join(r["expected"]) or "none"
        if "error" in r:
            out.append(f"| {r['patient_id']} | {expected} | - | ❌ error | - | - |")
            continue
        out.append(f"| {r['patient_id']} | {expected} | {r['final'] or 'no match'} ({r['final_decision']}) "
                   f"| {verdict[r['final_correct']]} | {r.get('first_expected_rank') or '-'} "
                   f"| {sum(r['timings_s'].values()):.0f} |")
    out += ["", "| metric | value |", "|---|---|"]
    for name, k in [("retrieval recall", "retrieval_recall"), ("candidate recall", "candidate_recall"),
                    ("inclusion kept", "inclusion_kept"), ("MRR", "mrr"), ("top-3 match rate", "top3_match_rate"),
                    ("final accuracy", "final_accuracy")]:
        out.append(f"| {name} | {fmt(s[k])} |")
    out.append(f"| false positives | {s['patients_w_false_positives']} patient(s) |")
    for r in rows:  # each patient's steps, folded
        if "error" in r:
            out += ["", f"**{r['patient_id']} error:** `{r['error']}`"]
            continue
        out += ["", f"<details><summary>{r['patient_id']} step by step</summary>", "",
                f"{r['summary']}", "",
                f"- retrieved (pool trials): {', '.join(r['retrieved_pool_trials']) or '-'}",
                "- ranking: " + ", ".join(f"{n}{'*' if n in r['expected'] else ''}" for n in r["candidates"])
                + " (* = expected)",
                "- step 3: " + (", ".join(f"{n}={t}" for n, t in r["tiers"].items()) or "-"),
                "- step 5: " + (", ".join(f"{n}={d}" for n, d in r["tried"].items()) or "-"),
                "- timings (s): " + ", ".join(f"{k} {v:.0f}" for k, v in r["timings_s"].items()),
                "", "</details>"]
    with open(path, "w") as f:
        f.write("\n".join(out) + "\n")


def run_one(api, pid, entry, pool, params):
    row = {"patient_id": pid, **entry}
    t0 = time.monotonic()
    try:
        row.update(score(entry["expected"], pool, fetch_match(api, pid, params)))
    except urllib.error.HTTPError as e:
        row["error"] = f"{e.code}: {e.read().decode(errors='replace')[:200]}"
    except (urllib.error.URLError, TimeoutError) as e:
        row["error"] = str(e)
    status = row.get("error") or {True: "right", False: "wrong", None: "unscored"}[row["final_correct"]]
    print(f"{pid}: {status} ({time.monotonic() - t0:.0f}s)", flush=True)
    return row


def rescore(path):
    # older runs predate some metrics - fill them in from the saved per-patient rows
    with open(path) as f:
        run = json.load(f)
    for r in run["patients"]:
        if "error" not in r:  # pre-filter runs: nothing filtered
            r.setdefault("filtered_out_expected", {})
            r.setdefault("n_filtered_out", 0)
        if "error" not in r and r["expected"]:
            r["top3_match"] = top3_match(set(r["expected"]), r["tried"])
    run["summary"] = summarize(run["patients"])
    print_summary(run["summary"])
    with open(path, "w") as f:
        json.dump(run, f, indent=2)
    print(f"\nupdated {path}")


def main():
    parser = argparse.ArgumentParser(description="score the matching pipeline against validation_matches.txt")
    parser.add_argument("patients", nargs="*", help="patient ids (default: every verified patient)")
    parser.add_argument("--api", default=os.environ.get("API_URL", "http://localhost:8000"))
    parser.add_argument("--k", type=int, help="retrieval top-k (default: the api's)")
    parser.add_argument("--include-unverified", action="store_true",
                        help="also score patients the generation check didn't agree w")
    parser.add_argument("--param", action="append", default=[], metavar="KEY=VALUE",
                        help="extra api query param, repeatable, e.g. --param demo_filter=true")
    parser.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL)
    parser.add_argument("--label", default="", help="name for this run in eval_runs/, e.g. title-ctx")
    parser.add_argument("--markdown", metavar="PATH", help="also write the results as markdown here")
    parser.add_argument("--fail-on-miss", action="store_true",
                        help="exit 1 unless every patient's match is right - errors and picks outside "
                             "the pool count as misses (ci's acceptance test)")
    parser.add_argument("--rescore", metavar="RUN_JSON",
                        help="recompute the summary of a saved run (e.g. after adding a metric), no api calls")
    args = parser.parse_args()

    if args.rescore:
        rescore(args.rescore)
        return

    pool, key = load_answer_key()
    unknown = [p for p in args.patients if p not in key]
    if unknown:
        sys.exit(f"not in {os.path.basename(MATCHES_FILE)}: {', '.join(unknown)}")
    ids = args.patients or [p for p, e in key.items() if e["verified"] or args.include_unverified]
    bad = [p for p in args.param if "=" not in p]
    if bad:
        sys.exit(f"--param needs KEY=VALUE, got {bad}")
    params = dict(p.split("=", 1) for p in args.param)
    if args.k:
        params["k"] = str(args.k)

    print(f"matching {len(ids)} patients via {args.api} {params or ''} ({args.parallel} at a time)...")
    with ThreadPoolExecutor(max_workers=args.parallel) as ex:
        rows = list(ex.map(lambda p: run_one(args.api, p, key[p], pool, params), ids))

    if args.patients:  # specific patients asked for -> show each step
        for r in rows:
            print_detail(r)
    else:  # full run -> just the misses
        for r in rows:
            if "error" in r or r["final_correct"] is False:
                print_detail(r)
    summary = summarize(rows)
    print_summary(summary)

    os.makedirs(RUNS_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out = os.path.join(RUNS_DIR, f"{stamp}{'_' + args.label if args.label else ''}.json")
    with open(out, "w") as f:
        json.dump({"api": args.api, "params": params, "label": args.label, "summary": summary, "patients": rows},
                  f, indent=2)
    print(f"\nsaved to {out}")
    if args.markdown:
        write_markdown(args.markdown, args.api, rows, summary)
    if args.fail_on_miss and not all(r.get("final_correct") is True for r in rows):
        sys.exit("acceptance test failed: not every patient got its expected match")


if __name__ == "__main__":
    main()
