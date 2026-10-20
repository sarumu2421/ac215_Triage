# Baseline model: LLM criterion parsing (Milestone 2)

## What the baseline does
Each trial's free-text eligibility criteria are first split into individual criteria by `split_criteria.py`. The baseline then gives each criterion to an LLM, which returns structured JSON:

```json
{"types": ["negation", "temporal"],
 "items": [{"concept": "major surgery unrelated to breast cancer", "negated": false,
            "threshold": null, "time_window": "within 4 weeks before enrollment"}]}
```

- `types`: one or more of `negation`, `temporal`, `numeric`, `demographic`, `administrative`. `administrative` was added because about 45% of criteria matched no keyword type, and many of those are consent, language or trial-participation rules that can't be checked against a patient record.
- `items`: one entry per separate check inside a criterion. A single criterion often holds several checks, e.g. "history of drug allergy, HIV, immunodeficiency, or organ transplant".
  - `concept`: what is checked
  - `negated`: true only if the criterion's own wording negates it ("**no** prior chemotherapy")
  - `threshold`: a cutoff or range as written (">= 60%", "18-75 years")
  - `time_window`: a time limit as written ("within 4 weeks before enrollment")

This structured output is what later steps (patient matching, the per-criterion rationale in the UI) build on.

## Why an LLM
| TF recommendation | What we did |
|---|---|
| Move beyond keyword/substring matching | Replaced the regex tagger with an LLM. The keyword tagger (`classify_criteria.py`) stays as the reference baseline to compare against |
| Use a model like Qwen | Qwen2.5-1.5B-Instruct, run locally with Hugging Face `transformers` (the same approach as babykev tutorial) |
| Fine-tune later | This zero-training baseline is the "before" number. The fine-tuned model uses the same base model, so the comparison isolates what fine-tuning adds |
| LLMs handle messy free-text criteria better than rules | Confirmed in early results: the LLM splits compound criteria and extracts time windows, which keywords can't do |
| LLM-based matching with rationale | Not in this baseline yet. Parsing criteria first; judging a patient against them is next step and needs synthetic patients |

## Data

- **Source:** ClinicalTrials.gov API v2 (`/api/v2/studies`), public, no key
- **Query:** condition "breast cancer", status `RECRUITING` or `NOT_YET_RECRUITING`
- **Size:** 3,264 trials as of 2026-10-12 (pulled in 4 paged requests, up to 1,000 per page)
- **Fields:** 8 protocol modules (identification, status, sponsor, description, conditions, design, arms/interventions, eligibility). The baseline uses `eligibilityModule.eligibilityCriteria`
- **Criteria per trial:** about 16 on average (4,690 criteria from a 300-trial sample)
- **Type frequency** (keyword tagger, 300-trial sample): numeric 32%, temporal 28%, negation 17%, demographic 10%, no type 45%

## Model, hyperparameters and versions

| Setting | Value | Why |
|---|---|---|
| Model | `Qwen/Qwen2.5-1.5B-Instruct` | Instruct version follows prompts without training; small enough for a laptop GPU |
| Libraries | `torch` 2.14.1, `transformers` 5.19.0 | Same major versions as the course tutorial |
| Decoding | greedy (`do_sample=False`, i.e. temperature 0) | Same input gives the same output, so results are reproducible |
| `max_new_tokens` | 400 | Enough room for the JSON of long compound criteria |
| Precision | float16 on GPU (Apple `mps` / CUDA), float32 on CPU | Halves memory |
| Prompting | system prompt with type definitions plus 3 short examples (few-shot) | Keeps a small model's output in valid JSON |
| Prompt version | `v2` (`PROMPT_VERSION` in `llm_parse.py`) | Bumped on every prompt change |

**Versioning and caching:** results go to the `llm_criteria` table, keyed by `(criterion_id, model, prompt_version)`. Every row records which model and prompt produced it, so several models and prompts can sit side by side for the same criterion. Re-runs skip criteria already parsed with the same text, model and prompt.

## Early results (experiment log)

### Setup
Trial NCT06234137 (17 criteria), run on an Apple M1 Pro (16 GB). The numbers below come from one trial and are early signals, not final accuracy.

### Run 1: prompt v1 vs v2

| | keyword tagger | Qwen v1 | Qwen v2 |
|---|---|---|---|
| Valid JSON | n/a | 17/17 | 17/17 |
| Time for 17 criteria | <1 s | 81 s | ~80 s |
| Criteria tagged `demographic` | 3 | 12 | 4 |
| Criteria tagged `negation` | 4 | 9 | 11 |
| Criteria tagged `administrative` | n/a | 1 | 2 |

**v1 → v2 changes:**
- Removed the section label (inclusion/exclusion) from the input, because v1 treated "exclusion" as "negation".
- Defined every type. `demographic` = age, sex, pregnancy, breastfeeding, menopausal status.
- Counted ranges as thresholds.
- Three short examples: one with negation, time window and a cutoff; one with no types ("Known HIV infection"); one demographic example with sex and an age range ("Women aged 20-65 years"). The demographic example was added after a first v2 draft left "Female patients aged 18-75" with no types. It doesn't come from the test trial, so the model can't copy the answer.

**What we observed:**
- **Demographic overuse fixed:** 12 → 4. "Female patients aged 18-75" is now correct: demographic + numeric, with separate sex and age items and threshold "18-75 years". Remaining error: "Known hormone receptor status (ER and PR)" tagged demographic.
- **Negation got worse:** 9 → 11. It's tagged on criteria with no negating words ("ECOG score 0-1", "HER2 expression-positive breast cancer", "Have serious comorbidities…"). Some exclusions were correctly cleared ("IV (metastatic) breast cancer").
- **A biomarker flip:** "HER2 expression-**positive** breast cancer" came back as concept "HER2 expression-**negative**". This is the most serious error, because a patient matcher built on it would invert the requirement.
- **Better time windows:** the contraception exclusion now has its full window ("during the entire trial period and within 7 months after the last study drug"), and "within 4 weeks before enrollment" is still right.
- **Still missed:** "ECOG score 0-1" has no threshold. The informed-consent criterion isn't tagged administrative. "within 2 weeks before screening" lands in `threshold` instead of `time_window`.
- On this trial the keyword tagger beats both prompts on negation (4 tags, mostly right), since words like "no/not/excluding" are a real signal. The LLM's advantage is in what keywords can't do: splitting compound criteria into separate checks and extracting time windows.
- A longer prompt didn't slow things down (an earlier v2 draft: 79 s vs 81 s for v1). Generation time is dominated by output length.
- Fixing one type through examples shifted errors to others. With one trial we can't tell whether v2 is better overall. That needs the evaluation set.

### Error types seen (both prompts)
1. Negation and biomarker polarity. The model tags negation where there's none, and flips biomarker status (positive ↔ negative). In an early test it read "patients with HER2-**negative** disease are **not** eligible" as requiring HER2-negative disease. This is the negation problem the Milestone 1 proposal is built around.
2. Missing numeric cutoffs. Lab values (ANC, LVEF, QTcF) packed into one long criterion were mostly dropped.
3. Adding reasons the trial never gave (seen in free-text answers), which matters for showing rationales to users later.

## Connecting the baseline to the app (pipeline → database → API)

These changes connect the baseline's output to the API, so the frontend can show real trials and Qwen results on the Milestone 1 wireframe screens.

### Data flow
```
main.py / load_db.py         fetch trials from CT.gov -> split -> keyword tags -> trials + criteria tables
llm_parse.py                 reads criteria from the database -> Qwen -> llm_criteria table
api (trials_api.py)          joins trials + criteria + llm_criteria -> JSON for the frontend
```
The Qwen step runs as its own command after `main.py`. Joining both into one `docker compose` run is the next step for the Docker/pipeline owner.

### Changes
- **Phase saved.** `trials.phase` (a list such as `{PHASE1,PHASE2}`) comes from `designModule.phases`. It shows as "Phase II" on the Candidate Trials cards. Observational studies (about 22% of open trials) have no phase and store null. 
- **`llm_parse.py` reads from the database.** Before, it fetched one trial from CT.gov and split it again itself. Now it parses criteria already loaded by `load_db.py` / `main.py`:
  - `python llm_parse.py` parses every loaded criterion without a Qwen result
  - `python llm_parse.py NCT...` parses just that trial
  - Criterion IDs come from the `criteria` table, so they always match.
  - One query (`criteria_to_parse`) finds what still needs parsing: criteria with no result for this model and prompt version, or whose text changed since they were parsed. Everything else is skipped.
  - The model is only loaded when there's something to parse.
- **API returns the new data.**
  - `GET /trials` adds `phase` and `n_criteria` (the "12 eligibility criteria checked" on each card).
  - `GET /trials/{nct_id}` adds `llm_types` and `llm_items` to each criterion, next to the keyword `tags`. Criteria without a Qwen result return empty lists, so the frontend works before Qwen has run. Stale results (from before a criterion's text changed) are hidden.
  - The API serves one model and prompt version at a time, set by the env vars `LLM_MODEL` (default `Qwen/Qwen2.5-1.5B-Instruct`) and `LLM_PROMPT_VERSION` (default `v2`). This allows switching to the 7B or fine-tuned model without code changes.

### Ex. API response (one criterion)
```json
{"section": "exclusion", "position": 11,
 "text": "Received major surgical operations unrelated to breast cancer within 4 weeks before enrollment ...",
 "tags": ["negation", "temporal", "numeric"],
 "llm_types": ["negation", "temporal"],
 "llm_items": [{"concept": "major surgical operation", "negated": false, "threshold": null,
                "time_window": "within 4 weeks before enrollment"}]}
```

### Wireframe coverage
| Screen | Real data now | Still placeholder (needs patients + matching) |
|---|---|---|
| 2. Candidate Trials | ID, title, phase, number of criteria | Likely Eligible / Needs Review / Likely Excluded tier |
| 3. Criterion Rationale | criterion text, section, type (keyword + Qwen) | patient value and pass / fail / needs review |
| 4. Review Queue | extracted checks (Qwen `llm_items`) | confirm / correct actions |
| 1. Patient Profile | none (Synthea, separate component) | everything placeholder |


### Notes:
- After pulling, run the ingester once (`main.py` or `load_db.py`) so the database gets the new `phase` column and `llm_criteria` table. Otherwise `GET /trials/{nct_id}` errors on a database whose tables were created before this change.
- Each person's local database is separate. For the frontend to show Qwen results without everyone running Qwen, the results need to be loaded into the shared Cloud SQL instance.


## How to run

All commands run from `src/ingester/`. The LLM libraries are in a separate `llm` dependency group, so the Docker image and the normal test run don't need torch.

```bash
# 1. local postgres (stands in for Cloud SQL)
docker run --name ms2-demo --rm -e POSTGRES_PASSWORD=postgres -p 5432:5432 -d postgres:16
export DB_HOST=localhost DB_PORT=5432 DB_USER=postgres DB_PASSWORD=postgres DB_NAME=postgres

# 2. quick check that the model loads and answers (first run downloads ~3 GB)
uv run --group llm python try_qwen.py "No prior CDK4/6 inhibitor within 12 months"

# 3. load the trial, then run the baseline on it (llm_parse.py reads criteria from the database,
# prints each criterion + its json, saves to llm_criteria)
uv run python load_db.py NCT06234137


# 4. look at the results
docker exec ms2-demo psql -U postgres -x -c "select criterion_id, text, types, jsonb_pretty(items) as items, valid_json from llm_criteria;"

# 5. clean up (--rm deletes the container and its data)
docker stop ms2-demo
```

## Tests

```bash
uv run pytest -v
```

- `tests/test_llm_parse.py` (13 tests) checks that the model's output is validated correctly (valid JSON, JSON inside code fences, broken JSON, unknown type names, missing or extra keys) and that the right criteria get picked for parsing (unparsed, already parsed, changed text, other model or prompt). It needs no model, so it runs anywhere.
- The rest of the suite covers fetching (including pagination past 1,000 trials), splitting, keyword tagging and database loading (including phase). 33 ingester tests pass, plus 4 API tests in `src/api` (`uv run pytest -v` there).

## Files

| File | Role |
|---|---|
| `fetch_trials.py` | CT.gov API client, with paging |
| `split_criteria.py` | splits eligibility text into criteria (regex) |
| `classify_criteria.py` | keyword baseline tagger (reference) |
| `try_qwen.py` | loads Qwen, `ask()` sends one prompt (model loading adapted from babykev) |
| `llm_parse.py` | **the LLM baseline**: prompt, output validation, caching, saving |
| `eval/make_eval_set.py`, `eval/LABELING.md` | picks the 50 eval criteria; the labeling guide (labels in `data/eval/`, DVC `eval_v1`) |
| `schema.sql` | tables `trials` (now with `phase`), `criteria`, `llm_criteria` |
| `src/api/trials_api.py` | `GET /trials`, `GET /trials/{nct_id}`, serving keyword tags and Qwen results |

## Known limitations
- Accuracy hasn't been measured yet. The evaluation set is now labeled and versioned (`eval_v1`, see below), but the scoring script isn't written yet.
- The LLM step runs locally with `uv run`. It isn't yet part of `docker compose` or `main.py`.
- Exceptions inside criteria ("prior malignancy, excluding cured carcinoma in situ") aren't represented.
- The criterion splitter's errors carry into the LLM step, because the LLM sees one already-split criterion.
- About 5 s per criterion on a laptop, so the full corpus (~50k criteria) needs a GPU VM.

## Next iteration
1. **Score against the evaluation set.** The set itself is done: 50 criteria picked by `eval/make_eval_set.py` (40 random, one per trial, plus 10 hard cases: biomarker polarity, exceptions, ranges, time windows), hand-labeled by two team members following `eval/LABELING.md`, with each labeler's notes on unclear cases. It is versioned with DVC as `data/eval/criterion_labels.csv`, tag `eval_v1`. The next step is a scoring script: keyword tagger vs Qwen v1 vs v2, precision, recall and F1 per type, reported separately for the random and hard sets.
2. **Larger model:** Qwen2.5-7B-Instruct on the team's GCP VM, same prompt and eval set.
3. **Fine-tuning:** the same base model with LoRA, measured against this baseline on the same eval set.
4. **Eligibility step:** given a (synthetic) patient, judge each criterion as met / not met / unknown with a short rationale. This is where TF-recommended LLM matching and rationales come in.
5. **Containerize** the LLM step and add it to the pipeline run.
