# make_eval_set.py - pick criteria for hand labeling (the eval set)
# 40 random criteria (1 each from 40 different trials) + 10 hard cases picked by
# text pattern. fixed seed, so the same run picks the same criteria from the same data.
# the model outputs are never looked at here, so selection can't favor any model
# run (from src/ingester): uv run python eval/make_eval_set.py
import csv
import os
import random
import re
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fetch_trials import fetch_trials
from split_criteria import split_criteria

SEED = 215
N_RANDOM = 40
# repo-root data/eval/ - every dataset lives under data/ and is versioned w DVC, not git
OUT = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data", "eval", "criterion_labels.csv"))
# used to tune the prompt (v1/v2), so scoring on it would make qwen look better than it is
EXCLUDE = {"NCT06234137"}

# hard cases: patterns where we've seen models struggle. a few of each, 10 total
HARD_PATTERNS = {
    "biomarker_polarity": (re.compile(r"\b(HER2|ER|PR|PgR|HR|hormone receptor)[\s-]*(positive|negative|\+|-)", re.IGNORECASE), 3),
    "exception": (re.compile(r"\b(except|excluding|with the exception of|unless)\b", re.IGNORECASE), 3),
    "range": (re.compile(r"\d+(\.\d+)?\s*(-|–|to)\s*\d+(\.\d+)?\s*(years|%|mg|weeks|months)", re.IGNORECASE), 2),
    "time_window": (re.compile(r"\bwithin\s+(the\s+)?(last\s+|past\s+)?\d+\s*(day|week|month|year)s?\b", re.IGNORECASE), 2),
}

LABEL_COLS = ["negation", "temporal", "numeric", "demographic", "administrative"]
COLUMNS = ["set", "hard_reason", "criterion_id", "nct_id", "section", "text"] + LABEL_COLS + ["notes"]


def load_criteria():
    # every open breast cancer trial, split into criteria, w the same ids as load_db.py
    trials = fetch_trials("breast cancer", ["RECRUITING", "NOT_YET_RECRUITING"])
    by_trial = {}
    for t in trials:
        nct_id = t["protocolSection"]["identificationModule"]["nctId"]
        text = t["protocolSection"]["eligibilityModule"].get("eligibilityCriteria", "")
        if nct_id in EXCLUDE or not text:
            continue
        crit = split_criteria(text)
        if crit:
            by_trial[nct_id] = [
                {"criterion_id": f"{nct_id}-{c['section']}-{i}", "nct_id": nct_id,
                 "section": c["section"], "text": c["text"]}
                for i, c in enumerate(crit)
            ]
    return by_trial


def pick(by_trial, rng):
    # sort first so the pick doesn't depend on the order the api returned trials in
    nct_ids = sorted(by_trial)
    rng.shuffle(nct_ids)

    # random set: 1 criterion from each of the first N_RANDOM trials
    random_set = [dict(rng.choice(by_trial[n]), set="random", hard_reason="") for n in nct_ids[:N_RANDOM]]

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


if __name__ == "__main__":
    # never overwrite labels by accident - they're hand work
    if os.path.exists(OUT) and "--force" not in sys.argv:
        sys.exit(f"{OUT} already exists (maybe w your labels!) - pass --force to overwrite")

    by_trial = load_criteria()
    rows = pick(by_trial, random.Random(SEED))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in COLUMNS})

    n_hard = sum(r["set"] == "hard" for r in rows)
    print(f"{date.today()}: picked {len(rows) - n_hard} random + {n_hard} hard criteria "
          f"from {len(by_trial)} trials -> {OUT}")
