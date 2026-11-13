# make_eval_set.py - pick criteria for hand labeling (the eval set)
# 40 random criteria (1 each from 40 different trials) + 10 hard cases picked by
# text pattern. fixed seed, so the same run picks the same criteria from the same data.
# the model outputs are never looked at here, so selection can't favor any model
# run (from src/ingester): uv run python eval/make_eval_set.py
#
# --add: 100 MORE random criteria (eval_v2 test set) -> criterion_labels_batch2.csv.
# same random process (sorted trials -> seeded shuffle -> 1 random criterion per trial), but:
#   - reads the dvc snapshot (dataset_v1) instead of live ct.gov, so anyone w the snapshot gets the same rows
#   - skips every trial already in criterion_labels.csv, so no criterion (or trial) repeats
#   - different seed, so it's a new draw. random only, no hard cases - the test set should look
#     like real criteria, so its scores are a fair estimate
#   run: uv run python eval/make_eval_set.py --add
import csv
import os
import random
import re
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fetch_trials import fetch_trials
from snapshot_trials import load_snapshot
from split_criteria import split_criteria

SEED = 215
N_RANDOM = 40
# repo-root data/eval/ - every dataset lives under data/ and is versioned w DVC, not git
OUT = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data", "eval", "criterion_labels.csv"))
# used to tune the prompt (v1/v2), so scoring on it would make qwen look better than it is
EXCLUDE = {"NCT06234137"}

# --add settings
ADD_SEED = 2152
N_ADD = 100
ADD_OUT = os.path.join(os.path.dirname(OUT), "criterion_labels_batch2.csv")
SNAPSHOT_DIR = os.path.join(os.path.dirname(OUT), "..", "ctgov")

# hard cases: patterns where we've seen models struggle. a few of each, 10 total
HARD_PATTERNS = {
    "biomarker_polarity": (re.compile(r"\b(HER2|ER|PR|PgR|HR|hormone receptor)[\s-]*(positive|negative|\+|-)", re.IGNORECASE), 3),
    "exception": (re.compile(r"\b(except|excluding|with the exception of|unless)\b", re.IGNORECASE), 3),
    "range": (re.compile(r"\d+(\.\d+)?\s*(-|–|to)\s*\d+(\.\d+)?\s*(years|%|mg|weeks|months)", re.IGNORECASE), 2),
    "time_window": (re.compile(r"\bwithin\s+(the\s+)?(last\s+|past\s+)?\d+\s*(day|week|month|year)s?\b", re.IGNORECASE), 2),
}

LABEL_COLS = ["negation", "temporal", "numeric", "demographic", "administrative"]
COLUMNS = ["set", "hard_reason", "criterion_id", "nct_id", "section", "text"] + LABEL_COLS + ["notes"]
# --add uses the columns our labeled sheet has now (one notes column each)
ADD_COLUMNS = COLUMNS[:-1] + ["salley-notes", "srinidhi-notes"]


def load_criteria(trials=None, skip=EXCLUDE):
    # every open breast cancer trial, split into criteria, w the same ids as load_db.py
    # (--add passes in the snapshot trials + skips the trials already labeled)
    if trials is None:
        trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"])
    by_trial = {}
    for t in trials:
        nct_id = t["protocolSection"]["identificationModule"]["nctId"]
        text = t["protocolSection"]["eligibilityModule"].get("eligibilityCriteria", "")
        if nct_id in skip or not text:
            continue
        crit = split_criteria(text)
        if crit:
            by_trial[nct_id] = [
                {"criterion_id": f"{nct_id}-{c['section']}-{i}", "nct_id": nct_id,
                 "section": c["section"], "text": c["text"]}
                for i, c in enumerate(crit)
            ]
    return by_trial


def pick_random(by_trial, rng, n):
    # sort first so the pick doesn't depend on the order the api returned trials in
    nct_ids = sorted(by_trial)
    rng.shuffle(nct_ids)
    # 1 random criterion from each of the first n trials
    return nct_ids, [dict(rng.choice(by_trial[t]), set="random", hard_reason="") for t in nct_ids[:n]]


def pick(by_trial, rng):
    # random set: 1 criterion from each of the first N_RANDOM trials
    nct_ids, random_set = pick_random(by_trial, rng, N_RANDOM)

    # hard set: from trials NOT in the random set, a few matches per pattern
    used_trials = set(nct_ids[:N_RANDOM])
    hard_set = []
    for reason, (pattern, n) in HARD_PATTERNS.items():
        matches = [
            c for nct in nct_ids[N_RANDOM:] if nct not in used_trials
            for c in by_trial[nct] if pattern.search(c["text"])
        ]
        for c in rng.sample(matches, n):
            hard_set.append(dict(c, set="hard", hard_reason=reason))
            used_trials.add(c["nct_id"])  # max 1 hard case per trial too
    return random_set + hard_set


def write_csv(path, rows, columns):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in columns})


def add_more():
    # never overwrite labels by accident - they're hand work
    if os.path.exists(ADD_OUT) and "--force" not in sys.argv:
        sys.exit(f"{ADD_OUT} already exists (maybe w your labels!) - pass --force to overwrite")
    with open(OUT) as f:
        labeled_trials = {r["nct_id"] for r in csv.DictReader(f)}

    trials, manifest = load_snapshot(SNAPSHOT_DIR)
    by_trial = load_criteria(trials, skip=labeled_trials | EXCLUDE)
    _, rows = pick_random(by_trial, random.Random(ADD_SEED), N_ADD)
    write_csv(ADD_OUT, rows, ADD_COLUMNS)
    print(f"picked {len(rows)} random criteria from {len(by_trial)} trials (snapshot "
          f"{manifest['snapshot_id']}, skipped {len(labeled_trials)} already-labeled trials) -> {ADD_OUT}")


if __name__ == "__main__":
    if "--add" in sys.argv:
        add_more()
        sys.exit(0)

    # never overwrite labels by accident - they're hand work
    if os.path.exists(OUT) and "--force" not in sys.argv:
        sys.exit(f"{OUT} already exists (maybe w your labels!) - pass --force to overwrite")

    by_trial = load_criteria()
    rows = pick(by_trial, random.Random(SEED))

    write_csv(OUT, rows, COLUMNS)

    n_hard = sum(r["set"] == "hard" for r in rows)
    print(f"{date.today()}: picked {len(rows) - n_hard} random + {n_hard} hard criteria "
          f"from {len(by_trial)} trials -> {OUT}")
