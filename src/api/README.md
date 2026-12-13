# api: HTTP API

FastAPI service, port 8000. Started by `docker compose up`. Setup, running and deployment: main [README](../../README.md).

## Details

- FastAPI, served by `uvicorn app:app` on port **8000**.
- **Login required:** every route except `GET /` and `GET /health` needs a Firebase login token (`Authorization: Bearer <id token>`, sent by the frontend); without one → 401. `auth.py` checks the token with Google's public keys against the Firebase project (= `GCP_PROJECT`). `AUTH_DISABLED=1` turns this off (local dev and CI tests only).
- Endpoints in `app.py`: `GET /` (placeholder) and `GET /health` (checks the database connection and that GCP credentials match `GCP_PROJECT`, and returns `version`: the deployed commit tag on GKE from `APP_VERSION`, `dev` elsewhere).
- `trials_api.py`: `GET /trials` and `GET /trials/{nct_id}` (trial list, and one trial with its criteria, keyword tags and Qwen results).
- `patients_api.py`: patients, per user. Saved patients have an `owner_id` (the Firebase user); synthetic ones have none and are shared, read-only.
  - `GET /patients`: the synthetic patients + **the signed-in user's saved ones** (`mine: true`, `label` = the Patient ID they typed), as full records (same shape as `chatgpt_patients.json`). The frontend's patient dropdown uses it.
  - `POST /patients`: save the form for the signed-in user. Gets a generated id (`U-xxxxxxxx`). Needs a Patient ID (422 without one); the same Patient ID twice for one user → 409 (not case-sensitive; other users can reuse it).
  - `PUT /patients/{patient_id}`: update one of your own saved patients (404 for synthetic or someone else's).
  - `GET /patients/{patient_id}/criteria` and `/match` return 404 for another user's patient.
- `matches_api.py`: **saved results** for the profile page, stored in the `saved_matches` table (`src/patients/schema.sql`): the patient as matched + the full `POST /patients/match` response + the Review Queue answers. Each belongs to the user and to one of their saved patients (deleted along with it).
  - `GET /matches`: the signed-in user's saved results, most recently changed first.
  - `POST /matches` (`{patient_id, patient, result, answers}`): save one. 404 ("save the patient first") unless `patient_id` is one of the user's saved patients; 422 if `result` isn't a match response.
  - `PUT /matches/{match_id}` (`{answers}`): replace the saved Review Queue answers (404 for someone else's).
- `retrieval_api.py` (RAG retrieval): the top-k inclusion criteria most similar to a patient, by cosine similarity over `criterion_embeddings` (filled by `embedder`).
  - `POST /patients/criteria?k=30`: body is the patient JSON (same shape as `chatgpt_patients.json` and the frontend's `toPatient()`). Retrieval only; the frontend calls `POST /patients/match`, which runs this as its first step. The patient doesn't need to be in the DB.
  - `GET /patients/{patient_id}/criteria?k=30`: the same search for a patient already in the `patients` table, e.g. `curl localhost:8000/patients/P001/criteria`.
  - How it works: the patient fields are turned into one text (`query_text` in the response), embedded with `gemini-embedding-2` on Vertex AI as a `task: search result | query: …`, then matched with pgvector's `<=>` operator. Each result has `rank`, `similarity`, the criterion (`criterion_id`, `section`, `position`, `text`) and its trial (`nct_id`, `brief_title`, `overall_status`, `phase`).
  - The model, dimensions and sections must match `embed_criteria.py`; they are copied as constants because containers can't import each other's code. Needs the same Vertex setup as `embedder` (Agent Platform User role).
  - Retrieval finds criteria *about* the same things as the patient, not criteria the patient *meets*. E.g. a HER2-positive patient can retrieve a "HER2-low" criterion. Judging pass/fail is done by matching (below).
- `matching_api.py` (trial matching): `POST /patients/match` (patient JSON body) and `GET /patients/{patient_id}/match`. Five steps:
  1. **Retrieve** the top-k inclusion criteria (`retrieval_api.py`).
  2. **Semantic score** per trial: the sum of its retrieved similarities divided by its total inclusion criteria. The best `MAX_CANDIDATES` (10) trials move on.
  3. **Inclusion check:** Gemini judges every inclusion criterion of each candidate (`met` / `not_met` / `unknown`, with a reason). Trials run in parallel (`MAX_PARALLEL` = 5). Each trial gets a tier: `likely_eligible` (all met), `needs_review` (some unknown) or `likely_excluded` (any not met).
  4. **Best pick:** Gemini ranks the candidates from steps 2 and 3 and picks the best, with reasoning (`inclusion_pick`).
  5. **Confirmation:** Gemini gets the patient and all of the top `MAX_CONFIRM_TRIES` (3) trials' criteria, including exclusion. It judges each exclusion criterion (`applies` / `does_not_apply` / `unknown`), decides `confirmed` / `needs_review` / `not_confirmed`, and writes `clinical_reasoning` (for the coordinator) and `patient_explanation` (plain language, for the patient). The three trials run in parallel; `match` is the best-ranked one that isn't rejected, and `match.tried[]` has the full result (decision, `clinical_reasoning`, exclusion verdicts) of all three, in ranking order. If all are rejected, it's `no_match` with a fixed message, and `tried[]` explains each.
  - The decision rules are enforced in code, not only by the model: an exclusion that applies, an inclusion not met, or no inclusion met at all always gives `not_confirmed` (`decision_overridden` shows when the model was too lenient).
  - Model: `gemini-3.8-flash` on Vertex (env `MATCH_MODEL`), with structured JSON output, temperature 0 and `thinking_level` `low` (env `MATCH_THINKING_LEVEL`). `low` gave the same verdicts as `high` in about 4 s instead of 30–50 s per call. Vertex 429s (busy shared capacity) are retried with backoff.
  - Takes about 25–90 s per patient, mostly the inclusion check and 429 retries. `timings_s` in the response shows the time per step. Verdicts can differ between runs even at temperature 0.
  - Not medical advice: `patient_explanation` defers the final decision to the patient's care team.
- **Try it in the terminal:** `try_match.py` runs the same matching for one patient and prints each step: the embedded patient text, the top-k criteria, the candidate table, the inclusion verdicts, the exclusion verdicts, the final result and the timings. Progress logs print while it runs. With Cloud SQL on, from `ac215_Triage/`:
  ```bash
  docker compose up -d cloud-postgres
  docker compose run --rm --no-deps api python try_match.py P001                  # full matching (~25-90 s)
  docker compose run --rm --no-deps api python try_match.py P001 --retrieval-only # vector search only (~1 s)
  docker compose run --rm --no-deps api python try_match.py my_patient.json --save out.json
  ```
  When the API is serving requests, the same progress logs show in `docker compose logs -f api`.
- All routes are listed at http://localhost:8000/docs.
- Mounts: `../secrets → /secrets`, `./src/api → /app`. Code edits show up in the container without rebuilding. Add `DEV=1` for auto-reload.
- Healthcheck: calls `/health` from inside the container.
- Dependencies: `fastapi`, `uvicorn[standard]`, `psycopg[binary]`, `google-auth[requests]`, `google-genai`. Dev: `pytest`, `pgserver`, `httpx`.
