# Labeling guide: criterion types

`data/eval/criterion_labels.csv` (repo root, versioned w DVC like every dataset under `data/`) holds 50 eligibility criteria to label by hand. These labels are the answer key that the keyword tagger, Qwen and Gemini are scored against.

- **40 random** (`set = random`): one criterion from each of 40 different trials. This is the honest estimate of accuracy.
- **10 hard cases** (`set = hard`): picked by text pattern (biomarker polarity, exceptions, ranges, time windows). They're reported separately, so they don't skew the random-set numbers.
- NCT06234137 is left out on purpose, because the prompt was tuned on it.

## How to label

For each row, put `1` in every type column that applies and `0` in the rest (a `0` shows the cell was labeled, not skipped). A criterion can have several types, or none.

Label from the text alone. Don't look at any model's output first.

| Type | Mark it when the criterion's own words... | Examples |
|---|---|---|
| `negation` | contain a negating word: no, not, without, never, except, excluding | "**No** prior chemotherapy", "...**excluding** cured carcinoma in situ" |
| `temporal` | contain a time window or history | "within 4 weeks", "prior to", "history of", "in the past 5 years" |
| `numeric` | contain a number cutoff or range | ">= 60%", "18-75 years", "<= 1.5 x ULN", "≤ 5cm" |
| `demographic` | are about age, sex, pregnancy, breastfeeding or menopausal status | "Female", "aged 18-75", "Pregnant patients", "postmenopausal" |
| `administrative` | are about consent, language, compliance, devices, or other trial participation | "signed informed consent", "speaks English", "enrolled in another trial" |

**Being in the exclusion list doesn't make a criterion `negation`.** For example, "Pregnant patients" (exclusion) is `demographic` only.

Use `notes` for anything unclear, so the decision can be explained later.

## Rules for unclear cases

Write down each decision the first time a case comes up, then apply it the same way every time after.

- *"Inability to swallow", "unable to", "non-":* negation or not?
- *Stage numbers ("Stage IV", "cN0-2"):* numeric or not?
- *A number in a name, not a cutoff ("CTCAE v6.0", "21-gene assay"):* numeric or not?
- *"Adult", "not yet adults":* demographic?
- *"Previously received", "prior treatment" without a time window:* temporal?
- (add your own)

## After labeling

Save the file as CSV (keep the column names). The scoring script compares each model's `types` to these columns and reports precision, recall and F1 per type, separately for the random and hard sets.

To regenerate the selection: `uv run python eval/make_eval_set.py --force`. **This overwrites `criterion_labels.csv`, including your labels.** The selection also depends on the live CT.gov data, so a later run can pick different criteria. The saved, DVC-versioned `criterion_labels.csv` is the official eval set.
