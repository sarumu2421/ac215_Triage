# bootstrap_ci.py - 95% confidence intervals for macro F1, + is model B really better than model A?
# the test set is only 100 criteria, so 1-2 criteria can move macro F1 a few points.
# bootstrap: draw 100 criteria from the test set w replacement (some twice, some not at all),
# score every model on that same draw, repeat 5000x. the middle 95% of the scores = the CI
# paired: same draw for both models each time -> how often B beats A + CI of the gap (B - A).
#   if the gap's CI includes 0, we can't say B is better on this test set
# reads existing prediction csvs (no re-predicting), scores w score_qwen.py's score() so numbers match
#
# run (from src/ingester):
#   uv run python eval/bootstrap_ci.py eval/predictions/qwen_v4.csv eval/predictions/qwen_v4_lora_n500.csv \
#     eval/predictions/qwen_v4_lora_n1000.csv eval/predictions/qwen_v4_lora_n1500.csv eval/predictions/gemini_v4.csv
#   paired comparisons: every pair, later file (B) vs earlier file (A) - list weakest -> strongest
#   so the gaps read as "how much better is B"
#   --split dev to bootstrap dev instead (default test). saves eval/bootstrap_ci.csv
import csv
import os
import random
import sys
from itertools import combinations

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from score_qwen import SPLITS, TYPES, is_tagged, read_csv, score  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "bootstrap_ci.csv")
N_BOOT = 5000
SEED = 215


def macro_f1(labels, preds, ids):
    # same math as score() (average of the 5 per-type F1s), on 0/1 lookups so 5000 draws are fast
    f1s = []
    for t in TYPES:
        tp = sum(labels[i][t] and preds[i][t] for i in ids)
        fp = sum(preds[i][t] and not labels[i][t] for i in ids)
        fn = sum(labels[i][t] and not preds[i][t] for i in ids)
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * p * r / (p + r) if p + r else 0.0)
    return sum(f1s) / len(TYPES)


def as_bits(rows, ids):
    # criterion_id -> {type: True/False}
    return {i: {t: is_tagged(rows[i], t) for t in TYPES} for i in ids}


def ci(values):
    s = sorted(values)
    return s[int(0.025 * len(s))], s[int(0.975 * len(s)) - 1]


if __name__ == "__main__":
    args = sys.argv[1:]
    split = "test"
    if "--split" in args:
        i = args.index("--split")
        split = args[i + 1]
        del args[i:i + 2]
    if not args:
        sys.exit("usage: bootstrap_ci.py <predictions.csv> ... [--split dev|test]")

    label_rows = read_csv(SPLITS[split])
    ids = sorted(label_rows)
    labels = as_bits(label_rows, ids)
    names = [os.path.splitext(os.path.basename(p))[0] for p in args]
    preds = {}
    for name, path in zip(names, args):
        rows = read_csv(path)
        missing = [i for i in ids if i not in rows]
        if missing:
            sys.exit(f"{path} is missing {len(missing)} {split} criteria, e.g. {missing[0]}")
        preds[name] = as_bits(rows, ids)
        # check the fast version matches score_qwen exactly
        assert abs(macro_f1(labels, preds[name], ids) - score(label_rows, rows, ids)[-1]["f1"]) < 1e-9

    # same random draws for every model (that's what makes the comparison paired)
    rng = random.Random(SEED)
    draws = [[rng.choice(ids) for _ in ids] for _ in range(N_BOOT)]
    boot = {n: [macro_f1(labels, preds[n], d) for d in draws] for n in names}

    print(f"\n{split} set: {len(ids)} criteria, {N_BOOT} bootstrap draws (seed {SEED})\n")
    print(f"  {'model':<22} {'macro F1':>8}   95% CI")
    out = []
    for n in names:
        point = macro_f1(labels, preds[n], ids)
        lo, hi = ci(boot[n])
        print(f"  {n:<22} {point:>8.2f}   [{lo:.2f}, {hi:.2f}]")
        out.append({"split": split, "model": n, "compared_to": "", "macro_f1": point, "ci_low": lo, "ci_high": hi, "p_better": ""})

    print(f"\n  paired: every model vs every model listed before it\n  {'B vs A':<45} {'gap':>6}   95% CI of gap   B better in")
    for a, b in combinations(names, 2):
        gaps = [y - x for x, y in zip(boot[a], boot[b])]
        gap = macro_f1(labels, preds[b], ids) - macro_f1(labels, preds[a], ids)
        lo, hi = ci(gaps)
        better = sum(g > 0 for g in gaps) / N_BOOT
        verdict = "" if lo > 0 or hi < 0 else "  (CI includes 0 -> no clear difference)"
        print(f"  {b + ' vs ' + a:<45} {gap:>+6.2f}   [{lo:+.2f}, {hi:+.2f}]   {better:>5.0%}{verdict}")
        out.append({"split": split, "model": b, "compared_to": a, "macro_f1": gap, "ci_low": lo, "ci_high": hi, "p_better": better})

    with open(OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        for r in out:
            w.writerow({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()})
    print(f"\nsaved to {OUT}")
