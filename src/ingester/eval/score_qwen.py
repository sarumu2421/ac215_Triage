# score_qwen.py - score qwen's criterion types against our hand labels (the ground truth)
# per type: TP / FP / FN, precision, recall, F1 + macro (average of the 5 types)
# scored separately on dev (the 50 we wrote the rules from) and test (the new 100, the honest score)
# each predictions file is a csv w criterion_id + the 5 type columns (1 = tagged, blank/0 = not)
# prints a table per file per split + appends every row to eval/scores.csv
# w --wandb, also logs each predictions file as one run to weights & biases

# to run (from src/ingester): uv run python eval/score_qwen.py eval/predictions/qwen_v2.csv eval/predictions/qwen_v3.csv eval/predictions/qwen_v4.csv
# w w&b: uv run --env-file ../../.env --group eval python eval/score_qwen.py qwen_v2.csv qwen_v3.csv qwen_v4.csv --wandb
#   (needs WANDB_API_KEY in the repo's .env,  --env-file loads it)
# other folders (the vertex pipeline reads/writes the bucket through its /gcs mount):
#   --eval-dir <folder>  where criterion_labels.csv + criterion_labels_batch2.csv are (default <repo>/data/eval)
#   --scores <file>      which scores csv to append to (default eval/scores.csv)
#   e.g. python eval/score_qwen.py /gcs/ac215-triage-data/pipeline_runs/<run id>/predictions/qwen_v4.csv \
#          --eval-dir /gcs/ac215-triage-data/eval --scores /gcs/ac215-triage-data/pipeline_runs/<run id>/scores.csv --wandb

import csv
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "eval"))

#hand labels (ground truth), one file per split, in the eval folder (default <repo root>/data/eval/)
# can add to in the future! (may add batch of labels if we hand-label more...)
SPLIT_FILES = {
    "dev": "criterion_labels.csv", #original 50
    "test": "criterion_labels_batch2.csv", #new 100
}
#full default paths - bootstrap_ci.py imports this
SPLITS = {split: os.path.join(EVAL_DIR, f) for split, f in SPLIT_FILES.items()}

#results file (default) - every run appends, so we keep the history of all runs.
#not in data/eval path since folder is dvc-versioned eval set, results would change its hash
SCORES = os.path.join(HERE, "scores.csv")

#flags that take a value (--eval-dir <folder>, --scores <file>) - so their values aren't read as predictions files
VALUE_FLAGS = ["--eval-dir", "--scores"]
SCORE_COLS = ["scored_at", "predictions", "split", "n", "type", "tp", "fp", "fn", "precision", "recall", "f1"]

TYPES = ["negation", "temporal", "numeric", "demographic", "administrative"]

#where --wandb runs go (team + project on wandb.ai)
WANDB_ENTITY = "sarumu2421-harvard-university"
WANDB_PROJECT = "ac215-triage"

#load a csv into a dict: criterion_id -> that row (a dict of column -> value)
def read_csv(path):
    with open(path, newline="") as f:
        return {r["criterion_id"]: r for r in csv.DictReader(f)}


#true if the cell has a "1", anything else means not tagged
def is_tagged(row, t):
    return row.get(t, "").strip() == "1"


#true if every label cell is blank -> means split hasn't been hand labeled yet
def unlabeled(labels):
    return all(not row.get(t, "").strip() for row in labels.values() for t in TYPES)


#prevents crashing if dividing by 0
def ratio(a, b):
    return a / b if b else 0.0


#returns one row per type + a macro row (no printing so the rows can go to a file / w&b)
def score(labels, preds, critera_ids):
    rows = []
    for type_name in TYPES:
        tp = fp = fn = 0
        for criteria in critera_ids:
            labeled = is_tagged(labels[criteria], type_name)  #what we labeled by hand
            predicted = is_tagged(preds[criteria], type_name)    #what qwen said
            if labeled and predicted:
                tp += 1  #TP: we labeled it and qwen tagged it correctly
            elif predicted:
                fp += 1  #FP: qwen tagged it but we didn't label it
            elif labeled:
                fn += 1  #FN: we labeled it but qwen missed it
            #not labeled or tagged = true negative, not needed for these scores

        precision = ratio(tp, tp + fp)  #of what qwen tagged, how much was right
        recall = ratio(tp, tp + fn)     #of what we labeled, how much qwen found
        f1 = ratio(2 * precision * recall, precision + recall)  #balance of the two
        rows.append({"type": type_name, "tp": tp, "fp": fp, "fn": fn,
                     "precision": precision, "recall": recall, "f1": f1})

    #macro = average over the 5 types, so rarer types (administrative) count as much as common ones.
    #tp/fp/fn blank (adding counts across types isn't what macro means)
    rows.append({"type": "macro", "tp": "", "fp": "", "fn": "",
                 **{m: sum(r[m] for r in rows) / len(TYPES) for m in ["precision", "recall", "f1"]}})
    return rows


def print_table(rows):
    print(f"  {'type':<15} {'TP':>3} {'FP':>3} {'FN':>3}  {'prec':>5} {'rec':>5} {'F1':>5}")
    for r in rows:
        print(f"  {r['type']:<15} {r['tp']:>3} {r['fp']:>3} {r['fn']:>3}  "
              f"{r['precision']:>5.2f} {r['recall']:>5.2f} {r['f1']:>5.2f}")


#the value after a flag, e.g. "--eval-dir /gcs/..." -> "/gcs/...". default if the flag isn't given
def flag_value(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def save_rows(rows, scores_path):
    os.makedirs(os.path.dirname(scores_path) or ".", exist_ok=True)
    new_file = not os.path.exists(scores_path)
    with open(scores_path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SCORE_COLS)
        if new_file:
            w.writeheader()
        for r in rows:
            w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()})


#score() rows -> flat w&b metric names, e.g. "test/negation/f1", "dev/macro/precision"
def wandb_metrics(split, rows):
    return {f"{split}/{r['type']}/{m}": r[m]
            for r in rows for m in ["tp", "fp", "fn", "precision", "recall", "f1"]
            if r[m] != ""} #macro has no tp/fp/fn


if __name__ == "__main__":
    scored_at = datetime.now().isoformat(timespec="seconds") #same stamp for every row of this run

    use_wandb = "--wandb" in sys.argv
    eval_dir = flag_value("--eval-dir", EVAL_DIR)
    scores_path = flag_value("--scores", SCORES)
    #everything else is a predictions file (skip the flags + the values after --eval-dir / --scores)
    flag_values = {flag_value(f, None) for f in VALUE_FLAGS}
    pred_paths = [a for a in sys.argv[1:] if not a.startswith("--") and a not in flag_values]
    if use_wandb:
        import wandb

    labels_by_split = {}
    for split, filename in SPLIT_FILES.items():
        path = os.path.join(eval_dir, filename)
        if not os.path.exists(path):
            print(f"skipping {split}: {path} not found")
            continue
        labels = read_csv(path)
        if unlabeled(labels):
            #blank labels would count as "not tagged" and score everything wrong
            print(f"skipping {split}: {os.path.basename(path)} has no hand labels yet")
            continue
        labels_by_split[split] = labels

    #score each predictions file (v2, v3, v4, etc) one after another, on each split
    for path in pred_paths:
        preds = read_csv(path)
        metrics = {} #every split's scores for this file, logged to w&b together
        for split, labels in labels_by_split.items():
            #skip split if qwen's csv is missing any of its labeled criteria
            missing = [cid for cid in labels if cid not in preds]
            if missing:
                print(f"\n{path} is missing {len(missing)} {split} criteria, e.g. {missing[0]} - skipping {split}")
                continue

            rows = score(labels, preds, labels.keys())
            print(f"\n=== {path} - {split} ({len(labels)} criteria) ===")
            print_table(rows)
            save_rows([{"scored_at": scored_at, "predictions": os.path.basename(path), "split": split,
                        "n": len(labels), **r} for r in rows], scores_path)
            metrics.update(wandb_metrics(split, rows))

        #one w&b run per predictions file, e.g. "qwen_v2". model + prompt version come from the csv
        if use_wandb and metrics:
            first = next(iter(preds.values()))
            run = wandb.init(
                entity=WANDB_ENTITY,
                project=WANDB_PROJECT,
                name=os.path.splitext(os.path.basename(path))[0],
                config={"model": first.get("model", ""),
                        "prompt_version": first.get("prompt_version", "")},
            )
            run.log(metrics)
            run.finish() #close it so the next file gets its own run

    print(f"\nsaved to {scores_path}")
