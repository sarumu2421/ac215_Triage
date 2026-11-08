# make_train_set.py - pick the criteria gemini labels for qwen fine-tuning (the training set)
# 1500 random criteria, 1 per trial, from the dvc snapshot (dataset_v1, ctgov-2026-10-16).
# same random process as the eval set (make_eval_set.py --add): sorted trials -> seeded shuffle ->
# 1 random criterion per trial. fixed seed, so anyone w the snapshot gets the same rows
#
# no leakage: skips every trial in the eval set (dev 50 + test 100), so no training criterion
# comes from a trial we score on. checked again at the end
# smaller runs (e.g. 500 / 1000) = the first N rows, so every size is a subset of the next
#
# run (from src/ingester): uv run python train/make_train_set.py
#   -> data/train/criteria.csv (criterion_id, nct_id, section, text), then label it w gemini:
#      uv run python train/gemini_label.py ../../data/train/criteria.csv ../../data/train/labels_v4.csv
import csv
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "eval"))

from make_eval_set import EXCLUDE, load_criteria, pick_random, write_csv  # noqa: E402
from snapshot_trials import load_snapshot  # noqa: E402

TRAIN_SEED = 3150
N_TRAIN = 1500

DATA_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data"))
SNAPSHOT_DIR = os.path.join(DATA_DIR, "ctgov")
EVAL_FILES = [os.path.join(DATA_DIR, "eval", f) for f in ("criterion_labels.csv", "criterion_labels_batch2.csv")]
OUT = os.path.join(DATA_DIR, "train", "criteria.csv")
COLUMNS = ["criterion_id", "nct_id", "section", "text"]


def eval_trials():
    # every trial in dev + test - none of their criteria can be trained on
    trials = set()
    for path in EVAL_FILES:
        with open(path, newline="") as f:
            trials |= {r["nct_id"] for r in csv.DictReader(f)}
    return trials


if __name__ == "__main__":
    # never overwrite by accident - gemini labels are keyed to these rows
    if os.path.exists(OUT) and "--force" not in sys.argv:
        sys.exit(f"{OUT} already exists - pass --force to overwrite")

    skip = eval_trials()
    trials, manifest = load_snapshot(SNAPSHOT_DIR)
    by_trial = load_criteria(trials, skip=skip | EXCLUDE)
    if len(by_trial) < N_TRAIN:
        sys.exit(f"only {len(by_trial)} trials left after skipping eval trials, need {N_TRAIN}")

    _, rows = pick_random(by_trial, random.Random(TRAIN_SEED), N_TRAIN)
    assert not {r["nct_id"] for r in rows} & skip, "a training criterion is from an eval trial"
    write_csv(OUT, rows, COLUMNS)
    print(f"picked {len(rows)} criteria (1 per trial) from {len(by_trial)} trials in snapshot "
          f"{manifest['snapshot_id']}, skipped {len(skip)} eval trials -> {OUT}")
