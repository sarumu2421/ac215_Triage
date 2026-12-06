# gate.py - the deploy gate: a retrained adapter becomes the production one only if it scores well enough
# last step of the retrain pipeline (src/workflow/cli.py --retrain): train -> predict -> score -> gate
#
# metric = macro F1 on the test 100 (average of the 5 types, the `macro` row score_qwen.py writes)
# PASS if both:
#   1. f1 >= FLOOR (0.90)                        - a broken / undertrained model never gets through
#                                                  (base qwen 0.39, lora n500 0.89, n1500 0.92 in ms3)
#   2. f1 >= production f1 - TOLERANCE (0.02)    - no noticeably worse than what we serve now. 0.02 not 0:
#                                                  w only 100 test criteria scores move by chance
#                                                  (ms3: n1000 vs n1500 = -0.01 [-0.05, +0.03])
# PASS    -> copy the adapter to <production>/model + write <production>/metrics.json
# BLOCKED -> exit 1, so the pipeline step shows failed + nothing is copied
# the gate only decides what gets promoted - it never changes the prompt, labels or training settings
#
# production folder (in the bucket, gs://ac215-triage-data/production/):
#   model/         the adapter the next ingestion run should tag w (llm_parse.py --adapter)
#   metrics.json   its test macro f1 + where it came from. no metrics.json yet = only the floor counts
#
# run (from src/ingester):
#   uv run python eval/gate.py --scores <run>/scores.csv --model <run>/model --production <production folder>
#   add --dry-run to only print PASS / BLOCKED (copies nothing)
import argparse
import csv
import json
import os
import shutil
import sys
from datetime import datetime

FLOOR = 0.90
TOLERANCE = 0.02


def read_f1(scores_path, split="test"):
    # test macro f1 from a score_qwen.py scores csv. the file is appended to, so take the last macro row
    with open(scores_path) as f:
        rows = [r for r in csv.DictReader(f) if r["split"] == split and r["type"] == "macro"]
    if not rows:
        sys.exit(f"no {split} macro row in {scores_path}")
    return float(rows[-1]["f1"])


def read_production_f1(production_dir):
    # f1 of the adapter we serve now, or None if nothing was promoted yet
    path = os.path.join(production_dir, "metrics.json")
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)["f1"]


def decide(new_f1, production_f1):
    # -> (passed, list of reasons it failed). both checks have to pass
    reasons = []
    if new_f1 < FLOOR:
        reasons.append(f"f1 {new_f1:.4f} < floor {FLOOR}")
    if production_f1 is not None and new_f1 < production_f1 - TOLERANCE:
        reasons.append(f"f1 {new_f1:.4f} < production {production_f1:.4f} - {TOLERANCE}")
    return not reasons, reasons


def promote(model_dir, production_dir, new_f1, scores_path):
    # replace production/model w the new adapter, then write metrics.json (last, so a half-done copy
    # never looks promoted). copies file contents only - the /gcs mount won't take permissions/timestamps
    # (shutil.copytree tries to copy those + fails there)
    target = os.path.join(production_dir, "model")
    if os.path.exists(target):
        shutil.rmtree(target)
    for root, _, files in os.walk(model_dir):
        dest = os.path.join(target, os.path.relpath(root, model_dir))
        os.makedirs(dest, exist_ok=True)
        for name in files:
            shutil.copyfile(os.path.join(root, name), os.path.join(dest, name))
    metrics = {"f1": new_f1, "metric": "test macro f1", "model_from": model_dir, "scores": scores_path,
               "promoted_at": datetime.now().isoformat(timespec="seconds")}
    with open(os.path.join(production_dir, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    return metrics


def main(argv=None):
    p = argparse.ArgumentParser(description="promote a retrained adapter only if it passes the f1 gate")
    p.add_argument("--scores", required=True, help="the run's scores.csv (score_qwen.py output)")
    p.add_argument("--model", required=True, help="the run's adapter folder (train/task.py output)")
    p.add_argument("--production", required=True, help="production folder: model/ + metrics.json")
    p.add_argument("--dry-run", action="store_true", help="only print the decision, copy nothing")
    args = p.parse_args(argv)

    new_f1 = read_f1(args.scores)
    production_f1 = read_production_f1(args.production)
    passed, reasons = decide(new_f1, production_f1)

    print(f"new model:  test macro f1 {new_f1:.4f}  ({args.model})")
    print(f"production: test macro f1 {production_f1:.4f}" if production_f1 is not None else "production: none yet")
    print(f"rule: f1 >= {FLOOR} and f1 >= production - {TOLERANCE}")
    if not passed:
        print("GATE: BLOCKED - " + "; ".join(reasons))
        return 1
    if args.dry_run:
        print("GATE: PASS (dry run, nothing copied)")
        return 0
    promote(args.model, args.production, new_f1, args.scores)
    print(f"GATE: PASS - adapter copied to {os.path.join(args.production, 'model')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
