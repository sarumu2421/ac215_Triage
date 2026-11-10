# plot_per_type.py - test F1 per type, before (prompt only, v4) -> after (LoRA n1500) (ms3 slides)
# reads eval/scores.csv (from score_qwen.py). if a predictions file was scored more than once,
# uses the latest scoring (last rows in the file)
#
# run (from src/ingester):
#   uv run --with matplotlib python eval/plot_per_type.py
#   saves ../../docs/evidence/ms3/1_training/f1_per_type_test.png
import csv
from pathlib import Path

import matplotlib.pyplot as plt

here = Path(__file__).parent
scores_csv = here / "scores.csv"
out = here / "../../../docs/evidence/ms3/1_training/f1_per_type_test.png"

before, after = "qwen_v4.csv", "qwen_v4_lora_n1500.csv"
types = ["negation", "temporal", "numeric", "demographic", "administrative"]
gray, orange, link = "#5b6270", "#c9592a", "#ecc3ad"

# f1[(predictions, type)] = test f1, later rows overwrite earlier ones
f1 = {}
with open(scores_csv) as f:
    for r in csv.DictReader(f):
        if r["split"] == "test" and r["predictions"] in (before, after):
            f1[(r["predictions"], r["type"])] = float(r["f1"])

fig, ax = plt.subplots(figsize=(8, 3.8), dpi=200)
for i, t in enumerate(types):
    y = len(types) - 1 - i
    b, a = f1[(before, t)], f1[(after, t)]
    ax.plot([b, a], [y, y], color=link, lw=6, solid_capstyle="round", zorder=1)
    ax.scatter(b, y, s=110, color=gray, zorder=2)
    ax.scatter(a, y, s=110, color=orange, zorder=2)
    ax.text(b - 0.025, y, f"{b:.2f}", va="center", ha="right", fontsize=10, color=gray)
    ax.text(a + 0.025, y, f"{a:.2f}", va="center", ha="left", fontsize=10, color=orange)

ax.set_yticks(range(len(types)))
ax.set_yticklabels([t.capitalize() for t in types][::-1], fontsize=11)
ax.set_xlim(0, 1.08)
ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0])
ax.set_ylim(-0.6, len(types) - 0.4)
ax.set_xlabel("test F1 per type (100 criteria)", fontsize=10, color="#5b6270")
ax.grid(axis="x", color="#e4e6ea")
ax.set_axisbelow(True)
for s in ["top", "right", "left"]:
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#e4e6ea")
ax.tick_params(axis="y", length=0)
ax.tick_params(axis="x", colors="#5b6270")

# legend: gray = before, orange = after
ax.scatter([], [], s=70, color=gray, label="prompt only (v4)")
ax.scatter([], [], s=70, color=orange, label="LoRA n1500")
ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, frameon=False, fontsize=10)

fig.tight_layout()
fig.savefig(out, facecolor="white")
print("saved", out.resolve())
