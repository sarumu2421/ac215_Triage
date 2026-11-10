# plot_f1_ci.py - chart of test macro F1 + 95% bootstrap CI per model (ms3 slides)
# reads eval/bootstrap_ci.csv (from bootstrap_ci.py), so rerun that first if predictions change.
# one row per model: dot = macro F1, line = 95% CI. only the per-model rows, not the paired gaps
#
# run (from src/ingester):
#   uv run --with matplotlib python eval/plot_f1_ci.py
#   saves ../../docs/evidence/ms3/1_training/f1_ci_test.png
import csv
from pathlib import Path

import matplotlib.pyplot as plt

here = Path(__file__).parent
ci_csv = here / "bootstrap_ci.csv"
out = here / "../../../docs/evidence/ms3/1_training/f1_ci_test.png"

# order + display names (top to bottom)
models = {
    "qwen_v4": "Prompt only (v4)",
    "qwen_v4_lora_n500": "LoRA n500",
    "qwen_v4_lora_n1000": "LoRA n1000",
    "qwen_v4_lora_n1500": "LoRA n1500 (final)",
    "gemini_v4": "Gemini (teacher)",
}
final = "qwen_v4_lora_n1500"
gray, orange, violet = "#8a8f99", "#c9592a", "#6d52b8"
colors = {"qwen_v4": gray, "gemini_v4": violet}  # rest = orange (fine-tuned)

# per-model rows = test split + nothing in compared_to
with open(ci_csv) as f:
    rows = {r["model"]: r for r in csv.DictReader(f) if r["split"] == "test" and not r["compared_to"]}

fig, ax = plt.subplots(figsize=(8, 3.6), dpi=200)
for i, (m, name) in enumerate(models.items()):
    f1, lo, hi = (float(rows[m][k]) for k in ("macro_f1", "ci_low", "ci_high"))
    y = len(models) - 1 - i
    ax.plot([lo, hi], [y, y], color=gray, lw=2.5, zorder=1)
    ax.scatter(f1, y, s=90 if m == final else 70, color=colors.get(m, orange), zorder=2)
    # number left of the ci for high scores (no room on the right), right for low ones
    if f1 > 0.6:
        ax.text(lo - 0.012, y, f"{f1:.2f}", va="center", ha="right", fontsize=10)
    else:
        ax.text(hi + 0.012, y, f"{f1:.2f}", va="center", ha="left", fontsize=10)

ax.set_yticks(range(len(models)))
ax.set_yticklabels(list(models.values())[::-1], fontsize=11)
ax.get_yticklabels()[len(models) - 1 - list(models).index(final)].set_fontweight("bold")
ax.set_xlim(0.2, 1.0)
ax.set_ylim(-0.6, len(models) - 0.4)
ax.set_xlabel("test macro F1 (95% bootstrap CI, 5,000 resamples)", fontsize=10, color="#5b6270")
ax.grid(axis="x", color="#e4e6ea")
ax.set_axisbelow(True)
for s in ["top", "right", "left"]:
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#e4e6ea")
ax.tick_params(axis="y", length=0)
ax.tick_params(axis="x", colors="#5b6270")

fig.tight_layout()
fig.savefig(out, facecolor="white")
print("saved", out.resolve())
