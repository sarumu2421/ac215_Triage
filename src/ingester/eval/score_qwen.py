# score_qwen.py - score qwen's criterion types against our hand labels (the ground truth)
# per type: TP / FP / FN, precision, recall, F1, over every criterion in the csv
# each predictions file is a csv w criterion_id + the 5 type columns (1 = tagged, blank/0 = not)

# to run (from src/ingester): uv run python eval/score_qwen.py qwen_v2.csv qwen_v3.csv qwen_v4.csv
#   ^ REPLACE qwen_v2.csv etc. w the paths to our saved qwen prediction csvs

import csv
import os
import sys

#path to the hand labels (ground truth): <repo root>/data/eval/criterion_labels.csv
LABELS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data", "eval", "criterion_labels.csv"))

TYPES = ["negation", "temporal", "numeric", "demographic", "administrative"]

#load a csv into a dict: criterion_id -> that row (a dict of column -> value)
def read_csv(path):
    with open(path, newline="") as f:
        return {r["criterion_id"]: r for r in csv.DictReader(f)}


#true if the cell has a "1", anything else means not tagged
def is_tagged(row, t):
    return row.get(t, "").strip() == "1"


#prevents crashing if dividing by 0
def ratio(a, b):
    return a / b if b else 0.0


def score(labels, preds, critera_ids):
    print(f"  {'type':<15} {'TP':>3} {'FP':>3} {'FN':>3}  {'prec':>5} {'rec':>5} {'F1':>5}")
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
        
        print(f"  {type_name:<15} {tp:>3} {fp:>3} {fn:>3}  {precision:>5.2f} {recall:>5.2f} {f1:>5.2f}")


if __name__ == "__main__":

    labels = read_csv(LABELS)

    #score each predictions file (v2, v3, v4) one after another
    for path in sys.argv[1:]:
        preds = read_csv(path)

        #stop if qwen's csv is missing any of the labeled criteria
        missing = [cid for cid in labels if cid not in preds]
        if missing:
            sys.exit(f"{path} is missing {len(missing)} labeled criteria, e.g. {missing[0]}")

        print(f"\n=== {path} ({len(labels)} criteria) ===")
        score(labels, preds, labels.keys())
