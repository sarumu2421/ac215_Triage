# patients: synthetic patient loader

Loads the LLM-generated synthetic patients into the `patients` table, builds the matching validation set, and scores the matcher. Run with `docker compose run --rm patients`. Setup and running: main [README](../../README.md).

## Details

- The patients were generated with an LLM (prompt in `src/patients/chatgpt_patients_prompt.md`) and saved as `data/patients/chatgpt_patients.json`, versioned with DVC like the trial snapshot (`data/patients.dvc` in git, the file in `gs://ac215-triage-data/dvc_store`; `dvc pull` fetches it): 100 patients, P001–P100. This replaces the earlier Synthea placeholder; we don't use Synthea.
- `load_patients.py` (the default command) applies `src/patients/schema.sql` and upserts every patient into the `patients` table. Re-running updates existing rows instead of duplicating them. To load a different file in the same format: `docker compose run --rm patients python load_patients.py <file>.json`.
- `patients` table: the fields matching filters on most (age, stage, ER/PR/HER2, ECOG, LVEF, ...) are their own columns. Nested data (treatment history, labs, metastases, surgeries, radiation) is `jsonb`. The full original record is also kept in `record`.
- Same Dockerfile template as `ingester` (Python + uv). Dependencies: `psycopg[binary]`. Dev: `pytest`, `pgserver`.
- Mounts: `../secrets → /secrets`, `./src/patients → /app`, `./data → /versioned-data` (read-only; `PATIENTS_FILE=/versioned-data/patients/chatgpt_patients.json`).

## Validation set (`generate_validation_patients.py`)

Builds a reference set for testing the matcher: 50 synthetic patients (`V001`-`V050`) made to match 1-3 specific trials each. One patient matches none. Gemini picks the targets from 30 drug trials (phase 1-4) in the database, writes each patient, and a separate Gemini call checks the patient against all 30 trials. A patient the check disagrees with is regenerated, up to 3 tries.

Needs the Cloud SQL instance on, with trials loaded and embedded (ingester + embedder). From the repo root:

```bash
docker compose build patients    # once, after google-genai was added
docker compose run --rm patients python generate_validation_patients.py
```

It writes three files here and loads the patients into the `patients` table:

- `validation_patients.json`: the patients, same format as `chatgpt_patients.json`. Re-load with `python load_patients.py validation_patients.json`.
- `validation_matches.txt`: the answer key. One tab-separated line per patient: id, matching NCT ids (`none` = no match), whether the check agreed, summary.
- `validation_reasons.json`: why each patient matches or doesn't match each trial, plus the check's verdicts.

The answer key is kept out of the patient records, since the matcher is given the whole record. A second run makes a different set, so the script refuses to overwrite an existing one unless you pass `--force`. `--no-load` writes the files without touching the database.

Observational and device studies (tumor banks, genetic testing, imaging) are left out of the pool. They accept almost any patient, or check things the record doesn't have (ethnicity, archived tissue), so a patient can't be made to clearly fail them.

Progress is saved to `validation_progress.json` as each patient finishes. If the run crashes (for example on Vertex 429 rate limits), run the same command again to continue with the same plan. The file is deleted once the set is complete.

## Scoring the matcher (`eval_matching.py`)

Runs the full matching pipeline (`GET /patients/{id}/match`) for the validation patients and checks each step against `validation_matches.txt`. Plain Python, no venv needed. The API must be running, either locally (`docker compose up`) or on Cloud Run.

```bash
python eval_matching.py                    # every verified patient, API on localhost:8000
python eval_matching.py V002 V017          # just these, w each step in detail
python eval_matching.py --api $API_URL     # the Cloud Run API
python eval_matching.py --k 50 --label k50 # a different retrieval top-k, named in eval_runs/
```

| Metric | What it measures |
|---|---|
| retrieval recall | expected trials that appear in the top-k retrieved criteria (step 1) |
| candidate recall | expected trials among the candidates sent to Gemini (step 2) |
| inclusion kept | expected candidates the inclusion check didn't mark `likely_excluded` (step 3) |
| MRR / top-3 hit rate | where the first expected trial lands in the final ranking (step 4) |
| final accuracy | the confirmed match is one of the expected trials (step 5); the no-match patient is right if it gets no match |
| false positives | patients confirmed for a pool trial they were built to fail |

A final match outside the 30-trial pool is counted as "outside the pool", not as wrong, because the patients weren't built to fail those trials. Each run is saved to `eval_runs/<date>_<label>.json`, so you can compare variants (chunking, k, model) side by side.
