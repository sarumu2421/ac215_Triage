# ac215_Triage

Clinical-trial matching app. Fetches trials from ClinicalTrials.gov, splits and classifies their eligibility criteria, embeds them with Gemini, stores them in a Cloud SQL (Postgres) database, and serves them through an HTTP API. Given a patient, a RAG pipeline retrieves the most similar criteria and Gemini judges the candidate trials, returning the best match with its reasoning. Synthetic patients (generated with an LLM, `data/patients/chatgpt_patients.json`, versioned with DVC) are loaded into the same database.


All services run in Docker and are orchestrated with `docker compose`. This README is the single source of setup documentation for every service.

---

## Repository layout

```
ac215_Triage/
├── docker-compose.yaml     # all services, networking, env wiring
├── .env.example            # template for .env (copy and fill in)
├── .env                    # your local config (git-ignored)
├── docker-volumes/         # local container data (git-ignored): hf-cache/ = Qwen model cache for llm-parser
├── .dvc/                   # DVC settings: remote = gs://ac215-triage-data/dvc_store (see Data versioning)
├── data/                   # versioned datasets: only the *.dvc pointer files are in git
│   ├── ctgov.dvc           #   -> data/ctgov/: ClinicalTrials.gov trial snapshot
│   ├── patients.dvc        #   -> data/patients/: synthetic patients
│   └── eval.dvc            #   -> data/eval/: hand-labeled criterion eval set
├── docs/                   # baseline writeup (ms2-baseline.md) + evidence/ (logs, screenshots, wireframes)
└── src/
    ├── api/                # FastAPI service (port 8000)
    ├── ingester/           # one-off job: fetch trials -> parse -> load into DB
    ├── patients/           # one-off job: load the synthetic patients into the DB
    ├── data-versioning/    # DVC container: version + fetch the datasets in data/
    ├── workflow/           # submits the Vertex AI Pipeline (predict -> score); see ML workflow
    └── frontend/           # React + Vite app (port 3000)
```

The GCP service-account key is kept **outside the repo**, in a `secrets/` folder next to `ac215_Triage/`, so it can't be committed by accident:

```
<parent folder>/
├── secrets/                # GCP service-account key (not in the repo)
│   └── <your-key>.json
└── ac215_Triage/           # this repo
```

`docker-compose.yaml` mounts it into the containers from `../secrets`.

---

## Milestone 2 evidence

Where each MS2 deliverable is shown. All files are in `docs/evidence/`.

| MS2 deliverable | Evidence |
|---|---|
| Screenshot of running instances (local + cloud) | `running_pipeline/running_containers_docker_desktop.png`, `running_pipeline/running_containers_terminal.png`, `gcp_cloud_sql_running.png`, `running_pipeline/running_instances.log` (`docker compose ps`, Cloud SQL `RUNNABLE`, `/health` OK) |
| Data / version tracking | [Data versioning](#data-versioning) below; `dvc_dataset_v1.log` (DVC push + restore from GCS), `gcs_bucket_dvc_store.png` (the bucket) |
| Pipeline runs end to end (logs) | `running_pipeline/load_trials.log` (500 trials loaded from the versioned snapshot into Cloud SQL, then embedded) |
| Sample input → output | Input `running_pipeline/sample_P005_input.json` (synthetic patient P005) → output `running_pipeline/full_retrieval_pipeline_P005.log` / `.json` (retrieval → Gemini inclusion check → ranking → exclusion check → final trial + reasoning) |
| RAG: one retrieval flow, query → retrieved context | `running_pipeline/vector_retrieval_only_P005.log` / `.json` (example below) |
| App mock-up + working skeleton (UI ↔ backend) | `frontend_wireframes/`: `Application_Wireframe_1_pt1.png` + `Application_Wireframe_1_pt2.png` (Patient Profile form), `Application_Wireframe_2_pt1.png` + `Application_Wireframe_2_pt2.png` (Candidate Trials from `POST /patients/match`, with per-criterion reasoning), `Application_Wireframe_3.png` (Review Queue wireframe, planned) |

### Retrieval example (patient P005)

Same patient throughout: the input file, both logs and the app screenshots.

1. **Input:** P005, a 72-year-old woman with ECOG 2 and HR-positive/HER2-low metastatic invasive lobular carcinoma after a CDK4/6 inhibitor and several endocrine therapies, currently on trastuzumab deruxtecan (`sample_P005_input.json`).
2. **Query:** the patient record turned into one text (`query_text` in the JSON, printed at the top of the log) and embedded with `gemini-embedding-2`.
3. **Retrieved context:** the inclusion criteria closest to that query by cosine similarity in pgvector (`criterion_embeddings`), each with its trial and similarity score. The top results are all about HR+/HER2− metastatic breast cancer after endocrine or CDK4/6 therapy, which fits P005's history. Example, `vector_retrieval_only_P005.log`:

   ```
     1  0.780  NCT05232006  Or patients with Hormonal receptor positive (HR+)/ Human epidermal gro
     2  0.780  NCT04305834  Progressed on prior endocrine therapy or palbociclib or ribociclib or
     3  0.777  NCT04529044  Participants must have experienced disease progression after at least
   ```

   This example uses `--k 10` for readability. The matching pipeline retrieves `k = 30` (`DEFAULT_K` in `retrieval_api.py`); the first 10 of those 30 are the same as this list (step 1 of `full_retrieval_pipeline_P005.log`).
4. **What the retrieved context feeds:** the retrieved criteria pick the 10 candidate trials, which Gemini then judges criterion by criterion (`full_retrieval_pipeline_P005.log`). Final result: NCT04986579 (Scalp Cooling in MBC), **needs review**, matching the app screenshots. Gemini's ranking of already-excluded trials can differ slightly between runs; the top match and its verdicts were the same across runs.

Reproduce (Cloud SQL on, from `ac215_Triage/`):

```bash
docker compose up -d cloud-postgres
docker compose run --rm --no-deps api python try_match.py P005 --retrieval-only --k 10   # retrieval only (~1 s)
docker compose run --rm --no-deps api python try_match.py P005                           # full matching (~25-90 s)
```

---

## Prerequisites

- Docker Desktop / Docker Engine **25+** (the healthchecks use `start_interval`) with Compose v2 (`docker compose`, not `docker-compose`)
- Access to the `ac215-triage` GCP project and a service-account JSON key
- Optional, for running Python code and tests outside Docker: [uv](https://docs.astral.sh/uv/) **0.10.9** (the same version pinned in the Dockerfiles). uv downloads Python 3.12 itself if needed (see [Local development environments](#local-development-environments))
- Optional, for running the frontend outside Docker: Node.js **22** (the version the frontend image uses)

---

## First-time setup

1. **Add the GCP key.** Create a `secrets/` folder **next to** `ac215_Triage/` (not inside it) and put the service-account JSON there:

   ```
   ../secrets/<your-key>.json      # relative to ac215_Triage/
   ```

   Any filename works. Point `GOOGLE_APPLICATION_CREDENTIALS` in `.env` at it (step 2). Every service, including the `cloud-postgres` proxy, reads the key from that variable.

2. **Create `.env`** from the template:

   ```bash
   cp .env.example .env
   ```

   | Variable | Purpose | Default in compose |
   |---|---|---|
   | `GCP_PROJECT` | GCP project ID; the API's `/health` check verifies credentials match it | — (required) |
   | `GOOGLE_APPLICATION_CREDENTIALS` | Path to the key **inside the container**, i.e. `/secrets/<your-key>.json`. Used by every service, including the Cloud SQL proxy | — (required) |
   | `CLOUD_SQL_CONNECTION_NAME` | Cloud SQL instance, `project:region:instance` | — (required) |
   | `VERTEX_LOCATION` | Vertex AI region for the Gemini calls in `embedder` and `api` | `global` |
   | `MAX_TRIALS` | How many trials `ingester` loads from the snapshot (`all` = every trial) | `10` |
   | `DB_PASSWORD` | Postgres password | — (required) |
   | `DB_USER` | Postgres user | `postgres` |
   | `DB_NAME` | Database name | `trials` |
   | `DB_PORT` | Postgres port | `5432` |

   `DB_HOST` is not in `.env`. Compose sets it to `cloud-postgres` for every service that needs the database.

   The API code also reads `MATCH_MODEL`, `MATCH_THINKING_LEVEL`, `LLM_MODEL` and `LLM_PROMPT_VERSION`, but `docker-compose.yaml` doesn't pass them to the container, so putting them in `.env` has no effect and the code defaults are used. To override one for a run, stop the running API (`docker compose stop api`) and start it with the variable set: `docker compose run --rm --service-ports -e MATCH_MODEL=<model> api`.

3. **Build the images:**

   ```bash
   docker compose build
   ```

---

## Running

All commands run from the `ac215_Triage/` directory.

### Full pipeline (one command)

```bash
docker compose --profile jobs up --build
```

This starts `cloud-postgres`, then runs `patients`, `ingester`, `llm-parser` and `embedder`. `llm-parser` and `embedder` start after `ingester` exits successfully. `api` waits until `ingester` exits successfully, so it never serves an empty database. `api` does not wait for `llm-parser`, because criteria without a Qwen result are served with empty `llm_types`/`llm_items`. If `ingester` fails, `api` does not start. `patients` loads the synthetic patients alongside the other jobs. Nothing waits on it; until it has run, the frontend's "Load synthetic patient" dropdown is empty.

### Individual commands

| Command | What it does |
|---|---|
| `docker compose up` | Starts only the app (`cloud-postgres` + `api` + `frontend`) and skips the data jobs |
| `docker compose up -d` | Same, detached |
| `docker compose run --rm ingester` | Runs the ingester job: loads trials from the versioned snapshot in `data/ctgov/` into the DB (10 by default; see `MAX_TRIALS`) |
| `docker compose run --rm -e MAX_TRIALS=all ingester` | Same, loading every trial in the snapshot (~45 min against Cloud SQL) |
| `docker compose run --rm data-versioning dvc pull` | Downloads the versioned datasets (trial snapshot, synthetic patients) from GCS into `data/` (see [Data versioning](#data-versioning)) |
| `docker compose run --rm llm-parser` | Runs Qwen over loaded criteria that have no result yet (fills `llm_criteria`) |
| `docker compose run --rm llm-parser python llm_parse.py NCT06234137` | Runs Qwen on one trial only |
| `docker compose run --rm --no-deps embedder` | Embeds loaded inclusion criteria that have no embedding yet with Gemini (fills `criterion_embeddings`). Needs `cloud-postgres` already running (`docker compose up -d cloud-postgres`); without `--no-deps` it re-runs the ingester first |
| `docker compose run --rm patients` | Loads the synthetic patients from `data/patients/chatgpt_patients.json` into the `patients` table (run `docker compose run --rm data-versioning dvc pull` first) |
| `docker compose run --rm ingester bash` | Opens a shell in the ingester container |
| `docker compose run --rm ingester python load_db.py NCT06234137` | Runs a specific ingester script |
| `docker compose run --rm api bash` | Opens a shell in the api container |
| `docker compose run --rm -e DEV=1 --service-ports api` | Runs the API with auto-reload on code changes |
| `docker compose ps` | Shows container status and health |
| `docker compose logs -f api` | Follows API logs |
| `docker compose down` | Stops and removes containers |

`ingester`, `llm-parser`, `embedder` and `patients` are in the `jobs` profile, so plain `docker compose up` skips them, and `--profile jobs` includes them. `docker compose run <name>` always works, and it starts `cloud-postgres` first if a job depends on it.

### Running the jobs against a local Postgres (no Cloud SQL)

Start a throwaway Postgres on the host:

```bash
docker run --name ms2-demo --rm -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=trials -p 5432:5432 -d pgvector/pgvector:pg16
```

`pgvector/pgvector:pg16` is Postgres 16 with the pgvector extension, which `embedder` needs. A plain `postgres:16` works for every job except `embedder`.

Then point a job at it. `--no-deps` skips `cloud-postgres`, and `-e` overrides the compose DB settings:

```bash
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres ingester
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres llm-parser
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres embedder
```

### Checking the API

```bash
curl http://localhost:8000/          # {"message": "triage API placeholder"}
curl http://localhost:8000/health    # 200 if DB + GCP checks pass, 503 otherwise
```

### Loading trial data into Cloud SQL (shared database)

Cloud SQL is the team's shared database (trials, criteria, Qwen results and synthetic patients). Loading data is a one-off job: one person runs it from their own machine, and the results then stay in Cloud SQL for everyone. Nothing needs to be deployed, and nobody else has to re-run it.

- **Data persists while the instance is stopped.** Stopping the instance turns off the server but keeps its disk, so trials and Qwen results are still there when it's turned back on. Only *deleting* the instance destroys data.
- **Everyone sees the data whenever the instance is on.** Any teammate's `docker compose up` (and later the frontend) reads the same tables. When the instance is off, nobody can reach it, but nothing is lost.
- **Nothing in the code turns the instance on or off.** The `cloud-postgres` proxy only connects to it. Start and stop it by hand (below or in the GCP console). Keep it stopped when not in use to save cost.

Steps, from `ac215_Triage/`:

```bash
# 0. make sure gcloud uses the account that has access to the ac215-triage project
gcloud auth list                     # the * should be on your course account
gcloud auth login                    # if not: log in and pick that account

# 1. turn the instance on and wait until it says RUNNABLE
gcloud sql instances patch trial-matcher-postgres --project ac215-triage --activation-policy=ALWAYS
gcloud sql instances describe trial-matcher-postgres --project ac215-triage --format='value(state)'

# 1b. get the versioned datasets (trial snapshot + synthetic patients) from GCS
docker compose run --rm data-versioning dvc pull

# 2. load trials + criteria from the snapshot (also applies schema.sql, adding any new columns/tables).
#    MAX_TRIALS=all loads every trial in the snapshot; the default is 10
docker compose run --rm -e MAX_TRIALS=all ingester

# 2b. load the synthetic patients (independent of the trials; run whenever the patient file changes)
docker compose run --rm patients

# 3. run Qwen on every criterion without a result yet (slow: CPU only in Docker)
docker compose run --rm llm-parser

# 3b. embed every inclusion criterion without an embedding yet with Gemini on Vertex AI (~30 s)
docker compose run --rm --no-deps embedder

# 4. optional: check through the API (criteria should have non-empty llm_types / llm_items)
docker compose up -d
curl http://localhost:8000/trials

# 5. stop the containers, then turn the instance off and confirm it says STOPPED
docker compose down
gcloud sql instances patch trial-matcher-postgres --project ac215-triage --activation-policy=NEVER
gcloud sql instances describe trial-matcher-postgres --project ac215-triage --format='value(state)'
```

Notes:

- `docker compose` connects with the service-account key in `../secrets/`, not your `gcloud` login. `gcloud` is only needed to turn the instance on and off.
- Steps 2, 2b, 3 and 3b are safe to re-run or interrupt. The patient loader loads the whole file in one transaction, so either every patient loads or none do. The ingester saves each trial separately. `llm-parser` saves after every criterion and `embedder` after every batch, and both skip criteria that are already done, so they continue where they stopped.
- Run step 2 after any change to `schema.sql`. The API errors on a database that is missing new columns or tables.
- `docker compose down` only stops local containers. The instance keeps running (and billing) until step 5's `NEVER` command.
- To try the jobs without Cloud SQL, use a local Postgres instead (see above).

---

## Data versioning

Datasets are versioned with **DVC** and stored in the GCS bucket `gs://ac215-triage-data/dvc_store`, following the course's data-versioning tutorial. Git holds only small pointer files (`data/*.dvc`, each with the dataset's content hash), and a git tag (`dataset_v1`, ...) names each version. The data itself is never committed: `.gitignore` excludes `data/ctgov/`, `data/patients/` and `data/eval/`.

Why it matters here: ClinicalTrials.gov changes daily, so the same search returns different trials over time. The pipeline loads trials from a saved, versioned snapshot instead of calling CT.gov live, so every result can be traced to the exact data it came from.

### What is versioned

| Dataset | Path (DVC pointer in git) | Made by | Contents |
|---|---|---|---|
| Trial snapshot | `data/ctgov/` (`data/ctgov.dvc`) | `src/ingester/snapshot_trials.py` | `trials.jsonl.gz` (every open breast cancer trial, full CT.gov JSON) + `manifest.json` (snapshot ID, CT.gov's data date, query, trial count, sha256) |
| Synthetic patients | `data/patients/` (`data/patients.dvc`) | LLM (prompt in `src/patients/chatgpt_patients_prompt.md`) | `chatgpt_patients.json`, 100 patients |
| Eval set | `data/eval/` (`data/eval.dvc`) | Hand-labeled by the team (test rows drawn by `src/ingester/eval/make_eval_set.py --add`) | `criterion_labels.csv` = dev, 50 criteria; `criterion_labels_batch2.csv` = test, 100 new criteria (1 per trial, no overlap w dev). Each labeled for 5 types, plus each labeler's notes. Version `eval_v2` |


Current version: **`dataset_v1`** = trial snapshot `ctgov-2026-10-16` (3,264 trials, CT.gov data as of 2026-10-16).

### Which data version each container uses

| Container | Reads | Writes | How the version is recorded |
|---|---|---|---|
| `ingester` | `data/ctgov/` snapshot (mounted at `/versioned-data`) | `trials`, `criteria`, `snapshots` tables | Each `trials` row has `snapshot_id`; the `snapshots` table holds that snapshot's manifest. `snapshot_id` null = loaded live from CT.gov before a snapshot existed |
| `llm-parser` | `criteria` | `llm_criteria` | Each row has `model` + `prompt_version`, and the exact `text` it parsed |
| `embedder` | `criteria` (inclusion only) | `criterion_embeddings` | Each row has `model` (`gemini-embedding-2`) and the exact `text` it embedded |
| `patients` | `data/patients/chatgpt_patients.json` (mounted at `/versioned-data`, `PATIENTS_FILE`) | `patients` table | The DVC version of `data/patients.dvc` in the checked-out commit |
| `api` | all tables above | — | Serves `LLM_MODEL` / `LLM_PROMPT_VERSION` results; matching uses `MATCH_MODEL` |
| `data-versioning` | `data/` | GCS bucket, `data/*.dvc` | — (it is the versioning tool) |

The derived tables (`criteria`, `llm_criteria`, `criterion_embeddings`) are not versioned separately: they are recomputed from a dataset version + the code, and each row records the model (and prompt version) that made it.

### Get the data (after cloning or pulling)

```bash
docker compose run --rm data-versioning dvc pull
```

Logs in with the service-account key from `.env` (or, if there is no key, your own `gcloud auth application-default login`). If the trial snapshot isn't there, `main.py` falls back to fetching live from CT.gov and leaves `snapshot_id` null, so the pipeline still runs.

### Make a new version

```bash
# 1. pull a fresh trial snapshot from CT.gov -> data/ctgov/ (or edit the patients file)
docker compose run --rm --no-deps ingester python snapshot_trials.py

# 2. track it + upload it to the bucket (inside the data-versioning container)
docker compose run --rm data-versioning dvc add data/ctgov
docker compose run --rm data-versioning dvc push

# 3. commit the pointer file and name the version (on your machine, like the tutorial)
git add data/ctgov.dvc
git commit -m "dvc: version ctgov snapshot <snapshot_id>"
git tag -a dataset_v2 -m "<what changed>"
git push --atomic origin <branch> dataset_v2

# 4. load it
docker compose run --rm -e MAX_TRIALS=all ingester
```

The same snapshot always produces byte-identical files (trials sorted, fixed gzip timestamp), so re-running step 1 on the same CT.gov data doesn't create a fake new version.

### Go back to a version

```bash
git checkout dataset_v1 -- data/ctgov.dvc     # the pointer file(s) as of that tag (dataset_v1 predates data/patients.dvc)
docker compose run --rm data-versioning dvc pull
```

`main.py` checks the snapshot's sha256 against its manifest before loading, so a corrupted or edited file is rejected.

Evidence (DVC push, bucket contents, restore from the bucket, loading the snapshot): `docs/evidence/dvc_dataset_v1.log`, `docs/evidence/gcs_bucket_dvc_store.png`, `docs/evidence/running_pipeline/load_trials.log`.

---

## Services

### `cloud-postgres`: Cloud SQL Auth Proxy

- Image: `gcr.io/cloud-sql-connectors/cloud-sql-proxy:2-alpine`. The `-alpine` variant is used because the healthcheck needs `wget`.
- Connects to the Cloud SQL instance in `$CLOUD_SQL_CONNECTION_NAME` using the key in `../secrets` (mounted read-only).
- Listens on `0.0.0.0`, so other containers reach the database at `cloud-postgres:5432`.
- Healthcheck: the proxy's built-in `/readiness` endpoint on port 9090. Every service that uses the database (`api`, `ingester`, `llm-parser`, `embedder`, `patients`) waits for it to be healthy before starting.

### `api`: HTTP API

- FastAPI, served by `uvicorn app:app` on port **8000**.
- Endpoints in `app.py`: `GET /` (placeholder) and `GET /health` (checks the database connection and that GCP credentials match `GCP_PROJECT`).
- `trials_api.py`: `GET /trials` and `GET /trials/{nct_id}` (trial list, and one trial with its criteria, keyword tags and Qwen results).
- `patients_api.py`: `GET /patients` (every row of the `patients` table, as the full original record, same shape as `chatgpt_patients.json`). The frontend's patient dropdown uses it.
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

### `ingester`: data ingestion job

- Pipeline scripts:
  - `fetch_trials.py`: pulls studies from the ClinicalTrials.gov v2 API (8 protocol modules), paging through every result
  - `snapshot_trials.py`: saves every open breast cancer trial as a versioned snapshot in `data/ctgov/` (see [Data versioning](#data-versioning))
  - `split_criteria.py`: splits eligibility text into individual inclusion/exclusion criteria
  - `classify_criteria.py`: multi-label keyword/regex tagging of criteria (negation, temporal, …)
  - `load_db.py`: applies `schema.sql` and loads a trial into Postgres (`python load_db.py <NCT_ID>`); stores phase, brief summary, conditions and `snapshot_id` per trial
  - `stress_test.py`: runs the splitter over ~200 trials and flags suspicious splits
- `main.py` (the default command) loads trials from the snapshot in `data/ctgov/` (checking its sha256 first), records the snapshot in the `snapshots` table and stamps each trial with its `snapshot_id`. `MAX_TRIALS` sets how many: default 10, `all` for every trial (the snapshot is sorted by NCT ID, so a limit loads the same trials every run). With no snapshot, it falls back to fetching live from CT.gov (`snapshot_id` null). Each run also applies `schema.sql`, which adds new columns and tables (e.g. `trials.phase`, `snapshots`, `llm_criteria`) to an existing database.
- Mounts: `../secrets → /secrets`, `./src/ingester → /app`, `./docker-volumes/data → /data` (not used by the current code), `./data → /versioned-data` (`SNAPSHOT_DIR=/versioned-data/ctgov`).
- Dependencies: `requests`, `psycopg[binary]`, `google-genai` (Gemini on Vertex AI, for `embedder`). Dev: `pytest`, `pgserver`.

### `llm-parser`: Qwen criterion parsing

- Same code and Dockerfile as `ingester`. It is built as its own image (`triage-llm-parser`) with the build arg `UV_SYNC_ARGS="--group llm"`, which adds `torch` and `transformers`. The plain ingester image stays small.
- Default command: `python llm_parse.py`. It parses every criterion in the DB that has no result for the current model and prompt version, and skips the rest.
- Mounts: `../secrets → /secrets`, `./src/ingester → /app` and `./docker-volumes/hf-cache → /home/app/.cache/huggingface`. The ~3 GB Qwen download happens only on the first run.
- Docker on a Mac has no GPU access, so the model runs on CPU in float32. That is much slower than running it natively with `mps` (see `docs/ms2-baseline.md`).

### `embedder`: criterion embeddings (RAG step 1)

- Same image as `ingester` (`triage-ingester`). Default command: `python embed_criteria.py`. `python embed_criteria.py <NCT_ID>` embeds one trial only.
- Embeds each **inclusion** criterion's text with `gemini-embedding-2` (768 dimensions; which sections get embedded is `SECTIONS` in `embed_criteria.py`) and saves it to `criterion_embeddings` (`criterion_id`, `model`, `text`, `embedding vector(768)`). An HNSW index on the table supports fast top-k search by cosine distance.
- Skips criteria already embedded with the same text and model, and re-embeds a criterion when its text changes. Like `llm_criteria`, the table has no foreign key, so reloading trials doesn't delete embeddings.
- Criteria are stored in Gemini's retrieval-document format, `title: none | text: <criterion>`. Queries searching them use `task: search result | query: <text>` (the patient query in `src/api/retrieval_api.py` does). `gemini-embedding-2` has no `task_type` setting, so the task goes in the text itself.
- Its table lives in `embeddings_schema.sql`, not `schema.sql`, because it needs the pgvector extension (`create extension vector`). Cloud SQL and the test Postgres (`pgserver`) have it. A plain `postgres:16` container doesn't; use `pgvector/pgvector:pg16`.
- Calls Gemini through **Vertex AI** (now named "Agent Platform" in the GCP console), so usage is billed to the GCP project and covered by GCP credits. It logs in with the same service-account key as the other services, so no API key is needed. Requirements: the **Agent Platform API** (`aiplatform.googleapis.com`) enabled, and the **Agent Platform User** role (`roles/aiplatform.user`) on the service account.
- On Vertex, `gemini-embedding-2` takes one text per request, so it makes one call per criterion and saves every 50. On a rate limit (429), it waits as long as Gemini asks and retries.
- We don't use a Gemini API key (AI Studio): those calls are billed to a separate Gemini prepay balance that GCP credits can't pay for.

### `patients`: synthetic patient loader

- The patients were generated with an LLM (prompt in `src/patients/chatgpt_patients_prompt.md`) and saved as `data/patients/chatgpt_patients.json`, versioned with DVC like the trial snapshot (`data/patients.dvc` in git, the file in `gs://ac215-triage-data/dvc_store`; `dvc pull` fetches it): 100 patients, P001–P100. This replaces the earlier Synthea placeholder; we don't use Synthea.
- `load_patients.py` (the default command) applies `src/patients/schema.sql` and upserts every patient into the `patients` table. Re-running updates existing rows instead of duplicating them. To load a different file in the same format: `docker compose run --rm patients python load_patients.py <file>.json`.
- `patients` table: the fields matching filters on most (age, stage, ER/PR/HER2, ECOG, LVEF, ...) are their own columns. Nested data (treatment history, labs, metastases, surgeries, radiation) is `jsonb`. The full original record is also kept in `record`.
- Same Dockerfile template as `ingester` (Python + uv). Dependencies: `psycopg[binary]`. Dev: `pytest`, `pgserver`.
- Mounts: `../secrets → /secrets`, `./src/patients → /app`, `./data → /versioned-data` (read-only; `PATIENTS_FILE=/versioned-data/patients/chatgpt_patients.json`).

### `data-versioning`: DVC

- Runs DVC for the datasets in `data/` (adapted from the course's data-versioning tutorial). `docker compose run --rm data-versioning` opens a shell; `docker compose run --rm data-versioning dvc <command>` runs one command (`dvc pull`, `dvc add`, `dvc push`, `dvc status -c`). Git commits and tags are made on your machine, outside the container.
- Profile `tools`: never starts with `docker compose up`, only with `docker compose run`.
- Mounts the whole repo at `/app` (DVC writes `.dvc` pointer files and needs `.git`), `../secrets → /secrets` (read-only) and `~/.config/gcloud` (read-only).
- Credentials: the service-account key from `GOOGLE_APPLICATION_CREDENTIALS` if set, otherwise your `gcloud auth application-default login`. The startup message says which one it uses. The service account has Storage Admin on the bucket.
- Unlike the tutorial, no `gcsfuse` / `--privileged`: the tutorial's images start in the bucket, ours are created locally, so DVC uploads them directly.
- Dependencies: `dvc`, `dvc-gs`.

### `frontend`: web app

- React 18 + Vite dev server on port **3000** (http://localhost:3000). Pages follow the mockups from MS1: Patient Profile, Candidate Trials, Review Queue.
- **Patient Profile** is a form for the fields breast cancer trials check most often (demographics, stage, ER/PR/HER2, BRCA and tumor mutations, metastatic sites and CNS status, therapy history, labs, exclusion flags). A blank field means unknown and becomes `null` in the patient JSON. "Load synthetic patient" fills the form from the `patients` table in Cloud SQL, via the API's `GET /patients`. The table must have been loaded first (`docker compose run --rm patients`).
- `src/patient.js` converts between the form and patient JSON in the same shape as the synthetic patients, plus `tumor_genomics` and `flags`. **Find Candidate Trials** sends that JSON to the API's `POST /patients/match` (about 25–90 s) and opens **Candidate Trials**, which shows:
  - a card for each of the top 3 trials from the final check, in ranking order, with its decision (Confirmed / Needs review / Not a match), the coordinator's `clinical_reasoning` and collapsible inclusion and exclusion verdicts. The best match is outlined.
  - a "No matching trial" message when all 3 are rejected.
  - the rest of the top 10 (#4–#10) below, with Gemini's one-line summary, marked "Needs review (exclusions not checked)".
  - The patient-facing `patient_explanation` isn't shown yet. Review Queue isn't connected yet.
- No profile; waits for `api` to be healthy, so `docker compose up` starts it.
- **Calling the API:** the browser calls `/api/...` on port 3000, and Vite's dev server forwards it to the API with `/api` stripped (`server.proxy` in `vite.config.js`; target `API_URL`, set to `http://api:8000` by compose, or `http://localhost:8000` outside Docker). Same origin for the browser, so the API needs no CORS setup. `src/api.js` has `fetchMatch(patient)` for `POST /patients/match` (full matching) and `fetchTopCriteria(patient, k)` for `POST /patients/criteria` (retrieval only). `findTrials()` in `App.jsx` calls `fetchMatch`; `fetchTopCriteria` isn't used by the UI.
- Mounts: `./src/frontend → /app` (hot reload).
- Without Docker: see [Local development environments](#frontend).

### Not yet added

- **trainer**: will run on the GCP VM that is already set up, and will be added to compose later.

---

## How the Docker setup is structured

### Python Dockerfiles (`api`, `ingester`, `patients`)

All three use the same template, so they stay consistent:

1. **Base:** `python:3.12-slim-bookworm`, pinned to a Debian release.
2. **Env:** `DEBIAN_FRONTEND=noninteractive`, `LANG=C.UTF-8`, `PYTHONUNBUFFERED=1` (so no logs are lost).
3. **uv:** copied from `ghcr.io/astral-sh/uv:0.10.9`, pinned to match local uv.
   - `UV_LINK_MODE=copy`, `UV_COMPILE_BYTECODE=1`
   - `UV_PROJECT_ENVIRONMENT=/.venv`: the venv lives **outside `/app`**, so the compose code mount (`./src/<svc>:/app`) doesn't hide installed packages.
4. **Security:** `apt-get upgrade`, apt cache removed, and the app runs as a non-root `app` user (uid 1000).
5. **Layer caching:** `pyproject.toml` + `uv.lock` are copied first, then `uv sync --locked --no-dev` runs with a BuildKit cache mount. Dependencies are reinstalled only when the lockfile changes. `--locked` fails the build if `uv.lock` is out of date.
6. **Source:** copied last.
7. **Entrypoint:** `docker-entrypoint.sh`.

The `ingester` Dockerfile also takes a build arg, `UV_SYNC_ARGS` (empty by default). Compose builds `llm-parser` from the same Dockerfile with `UV_SYNC_ARGS="--group llm"`, which adds `torch` and `transformers` to that image only.

### Other Dockerfiles

- **`data-versioning`:** same Python + uv template, plus `git` (DVC needs it). Compose mounts the whole repo at `/app`, which would hide anything copied there, so the entrypoint is copied to `/home/app/docker-entrypoint.sh` instead.
- **`frontend`:** `node:22-bookworm-slim`, running as the image's non-root `node` user (uid 1000). `package.json` + `package-lock.json` are copied first and installed with `npm ci` (exact lockfile versions), then the source. Compose bind-mounts `./src/frontend` at `/app` and adds an anonymous volume at `/app/node_modules`, so the image's installed packages aren't hidden by the mount. `CHOKIDAR_USEPOLLING=true` makes hot reload work across the Docker Desktop mount on a Mac.
  - Compose reuses that anonymous volume when it recreates the container. After changing frontend dependencies, run `docker compose up --build -V` (`--renew-anon-volumes`) so the old `node_modules` isn't kept.

### Entrypoint scripts

Every `docker-entrypoint.sh` follows the same pattern:

```bash
set -e
echo "... container is running!!!"
if [ $# -gt 0 ]; then exec "$@"; fi   # pass-through: `docker compose run <svc> bash`
exec <default command>
```

| Service | Default command |
|---|---|
| `api` | `uvicorn app:app --host 0.0.0.0 --port 8000` (adds `--reload` if `DEV=1`) |
| `ingester` | `python main.py` (`llm-parser` and `embedder` use the same image and override it with `command:` in compose) |
| `patients` | `python load_patients.py` |
| `frontend` | `npm run dev` |
| `data-versioning` | `/bin/bash`. Before that it marks `/app` as a safe git directory and prints which GCP login DVC will use |

`exec` makes the process PID 1, so it receives stop signals from Docker directly.

### Compose conventions

- **Names:** images are `triage-<service>`, containers are `triage-<service>`, and the network is `triage-network`.
- **Profiles:** one-off jobs (`ingester`, `llm-parser`, `embedder`, `patients`) use `profiles: ["jobs"]`, so `up` starts only long-running services. `data-versioning` uses `profiles: ["tools"]` and only runs with `docker compose run`.
- **Startup order:** `depends_on` with `condition: service_healthy`, so nothing connects to the DB before the proxy is ready. `api` also depends on `ingester` with `condition: service_completed_successfully` and `required: false`. That dependency applies only when the jobs profile is active and is ignored otherwise.
- **Healthchecks:** `cloud-postgres` and `api` have one (`frontend` doesn't), with `start_interval: 2s` for fast readiness during startup and `interval: 30s` after that.
- **Config:** values come from `.env`. Optional ones use `${VAR:-default}`.
- **Mounts:** `../secrets` (next to the repo) is shared by every service that needs GCP. Source code is bind-mounted for live editing. `./docker-volumes/hf-cache` keeps the Qwen download for `llm-parser`.

---

## Local development environments

Docker is all you need to run the app. A local environment is only for running tests, scripts or the frontend outside a container, and for editor autocomplete.

### Python services (`api`, `ingester`, `patients`, `data-versioning`)

Each service folder under `src/` is its own uv project with its own virtual environment. They don't share packages and can't import each other's code (the same is true inside Docker).

```bash
cd src/api          # or src/ingester, src/patients, src/data-versioning
uv sync             # creates src/api/.venv: dependencies + the dev group (pytest, pgserver, ...)
uv run pytest       # runs a command inside that .venv, no activation needed
source .venv/bin/activate   # optional: activate it in your shell instead
```

- The local `.venv` is separate from the container's `/.venv`. Both are built from the same `uv.lock`, but the Docker images leave out the dev group (`--no-dev`). `.venv/` is git-ignored and excluded from the Docker build context.
- Every project needs Python 3.12+. uv downloads it if it isn't installed. If uv picks a newer Python and `pgserver` fails to install ("only has wheels with … `cp312`"), use `uv sync --python 3.12`.
- `ingester`'s Qwen packages are in an optional group: `uv sync --group llm`, or `uv run --group llm python llm_parse.py`. They're large (torch). Natively on a Mac, Qwen runs on the GPU (`mps`); in Docker it's CPU only.
- `ingester`'s eval scoring can log to Weights & Biases (entity `sarumu2421-harvard-university`, project `ac215-triage`), one run per predictions file. `wandb` is in its own group. Put your key from wandb.ai/authorize in `.env` as `WANDB_API_KEY`, then run `uv run --env-file ../../.env --group eval python eval/score_qwen.py eval/predictions/qwen_v2.csv ... --wandb` (`--env-file` loads the key; `wandb` reads it from the environment, so no `wandb login` is needed). Without `--wandb` the script only prints and writes `eval/scores.csv`.
- In your editor, select `src/<service>/.venv/bin/python` as the interpreter for that folder.
- Tests need no database setup (`pgserver` starts a throwaway Postgres). Scripts that touch the database default to `DB_HOST=cloud-postgres`, which only resolves inside the compose network. Outside Docker, point them at a Postgres you can reach, e.g. the local one from [Running the jobs against a local Postgres](#running-the-jobs-against-a-local-postgres-no-cloud-sql) with `DB_HOST=localhost DB_PASSWORD=postgres`.

### Frontend

Needs Node.js 22.

```bash
docker compose up -d api   # the API (and cloud-postgres) in Docker, on localhost:8000
cd src/frontend
npm ci                     # installs exact lockfile versions into src/frontend/node_modules
npm run dev                # http://localhost:3000, proxies /api/... to http://localhost:8000
```

Don't run this while the compose `frontend` container is up; both use port 3000.

---

## Dependencies

Dependencies are managed with **uv** (`pyproject.toml` + `uv.lock`) for the Python services and **npm** (`package.json` + `package-lock.json`) for the frontend.

```bash
cd src/api        # or src/ingester, src/patients, src/data-versioning
uv add <package>  # updates pyproject.toml and uv.lock
docker compose build api
```

```bash
cd src/frontend
npm install <package>                    # updates package.json and package-lock.json
docker compose up --build -V frontend    # -V: don't reuse the old node_modules volume
```

---

## Tests

Tests run locally with uv. The `pgserver` dev dependency provides a throwaway local Postgres, so Cloud SQL is not needed:

```bash
cd src/api && uv run pytest
cd src/ingester && uv run pytest
cd src/patients && uv run --python 3.12 pytest
```

- The patients tests load `data/patients/chatgpt_patients.json`, so run `docker compose run --rm data-versioning dvc pull` first.
- `pgserver` only ships Python 3.12 wheels. If `uv` picks a newer Python (e.g. "pgserver only has wheels with … `cp312`"), add `--python 3.12`.

---

## Troubleshooting

- **`cloud-postgres` stays unhealthy:** check that the instance is on (`RUNNABLE`), check `CLOUD_SQL_CONNECTION_NAME`, and check that `GOOGLE_APPLICATION_CREDENTIALS` matches the key's filename in `../secrets/` (`/secrets/<filename>`). Run `docker compose logs cloud-postgres`. If the logs say "ready for new connections" but the container is still unhealthy, make sure the healthcheck uses `127.0.0.1`, not `localhost`. In the alpine image `localhost` resolves to IPv6 `::1`, which the proxy's health server doesn't listen on.
- **`gcloud`: "no instance found … or you are not authorized":** `gcloud` is logged in as an account without access to the project. Run `gcloud auth list` to check, then `gcloud auth login` with your course account. Switch back later with `gcloud config set account <email>`.
- **`gcloud`: "must be set to a valid project ID":** the project ID has quote marks around it, e.g. when copied from `.env` (`GCP_PROJECT="ac215-triage"`). Pass it without quotes: `--project ac215-triage`.
- **`embedder`: `403 PERMISSION_DENIED … aiplatform.endpoints.predict`:** the service account is missing the **Agent Platform User** role, or it was just added; new roles can take a minute or two to take effect.
- **`embedder`: `extension "vector" is not available`:** the database has no pgvector. Locally, run Postgres from `pgvector/pgvector:pg16` instead of `postgres:16`. Cloud SQL has pgvector built in.
- **`/health` returns 503:** the response body says whether the DB or the GCP check failed. Check `DB_PASSWORD`, `DB_NAME`, and `GCP_PROJECT`.
- **Build fails at `uv sync --locked`:** `uv.lock` is out of date. Run `uv lock` in that service directory.
- **Code changes not picked up by the API:** run with `-e DEV=1`, or restart with `docker compose restart api`.

---

## ML workflow (Vertex AI Pipelines)

An automated evaluation pipeline on Vertex AI Pipelines (Agent Platform Pipelines). One command runs two steps in the cloud:

1. **Predict**: Qwen2.5-1.5B tags the 150 hand-labeled eval criteria (dev 50 + test 100) with prompt v4, on an NVIDIA T4 GPU (`src/ingester/eval/predict_qwen.py`).
2. **Score**: compares those predictions with the hand labels: TP / FP / FN, precision, recall and F1 per type plus the macro average, and logs the run to W&B (`src/ingester/eval/score_qwen.py --wandb`).

Score starts only after Predict succeeds, and reads the file Predict just wrote. Each run gets its own folder in the bucket, so runs never overwrite each other:

```
gs://ac215-triage-data/
├── eval/                          # hand labels: criterion_labels.csv (dev), criterion_labels_batch2.csv (test)
│   └── predictions/qwen_v4.csv    # an existing predictions file, used by --score to test scoring alone
└── pipeline_runs/<run id>/
    ├── predictions/qwen_v4.csv    # written by Predict
    └── scores.csv                 # written by Score
```

Example run `nfvywe7m` (Predict → Score, both succeeded): macro F1 **0.4734 (dev)** and **0.3685 (test)**. That matches the local qwen_v4 results exactly, so the GPU run in the cloud reproduces the local predictions.

### How it is built

The layout follows the class tutorial ([dlops-io/ml-workflow](https://github.com/dlops-io/ml-workflow)):

| Tutorial | This repo |
|---|---|
| Each step's container is callable: its entrypoint runs the arguments it's given | Both steps run the **ingester image** (`ingester-train`): ingester code + `llm`, `train` and `eval` dependency groups. Its `docker-entrypoint.sh` already runs any command it's given |
| Images are built and pushed (`docker-build-push.sh` → Docker Hub) | Built with **Cloud Build** (`src/ingester/cloudbuild.yaml`) → **Artifact Registry** (`triage-artifact-repo/ingester-train:<commit>`), so no local disk space or Apple-silicon emulation is needed |
| The scripts take `--bucket` to know where the data is | `predict_qwen.py` takes `--eval-dir` / `--out-dir`, and `score_qwen.py` takes `--eval-dir` / `--scores`. The pipeline passes `/gcs/ac215-triage-data/...`, Vertex's mount of the bucket. The defaults are unchanged, so local runs work as before |
| `src/workflow/`: a container that compiles and submits the pipeline | Same: `Dockerfile`, `docker-shell.sh`, `docker-entrypoint.sh`, `pyproject.toml` (`kfp`, `google-cloud-aiplatform`) |
| `cli.py`: `@dsl.container_component` per step, `@dsl.pipeline`, compile to YAML, `aip.PipelineJob(...).run(service_account=...)`, steps chained with `.after()` | Same, in `src/workflow/cli.py`: `predict_step()` and `score_step()`, used by `--predict`, `--score` and `--pipeline` |

The Predict step requests 1 × T4, 4 CPUs and 15 GB of memory (like `train/submit_job.sh`). It also sets `LD_LIBRARY_PATH` so PyTorch finds Vertex's GPU driver, and `HF_HOME=/tmp/huggingface` because the default Hugging Face cache folder isn't writable in a pipeline step. The Score step gets `WANDB_API_KEY`.

### One-time GCP setup

All in project `ac215-triage`, region `us-central1`.

- **APIs:** Vertex AI (Agent Platform), Cloud Storage, Artifact Registry, Cloud Build.
- **`triage-service-acc`** (the pipeline steps and the Cloud Build build run as this account; `docker-shell.sh` uses its key): Agent Platform User, Storage Admin, Service Account User, Artifact Registry Writer, Logs Writer.
- **Whoever submits builds or pipelines** (your own account): Cloud Build Editor, Service Account User (to run things as `triage-service-acc`), Service Usage Consumer, and Storage Admin (gcloud uploads build sources to `ac215-triage_cloudbuild`).
- **Bucket:** upload the two label files to `gs://ac215-triage-data/eval/` (from `data/eval/` after `dvc pull`). `pipeline_root/` and `pipeline_runs/` are created automatically.
- **GPU quota:** 1 T4 in us-central1. Don't run a training job and a pipeline there at the same time; the step waits for the GPU.

### Build the image (after changing code the steps run)

The image holds a copy of `src/ingester` from build time. So after changing anything there (eval scripts, prompts, `train/task.py`), rebuild it and point the workflow at the new tag. Run this from **Cloud Shell** (it has `gcloud`):

```bash
# once: gh auth login, then clone. after that: cd ~/ac215_Triage && git pull
git clone https://github.com/sarumu2421/ac215_Triage.git && cd ac215_Triage
git checkout <branch>
gcloud config set project ac215-triage

# commit + push your changes first: the tag is the commit, so each image matches real code
gcloud builds submit src/ingester --config src/ingester/cloudbuild.yaml \
  --substitutions _TAG=$(git rev-parse --short HEAD)
```

Watch it in **Cloud Build → History** (about 10–25 min, mostly installing PyTorch). Then set `INGESTER_IMAGE=...ingester-train:<new tag>` in `src/workflow/docker-shell.sh`. Changes to `src/workflow/cli.py` itself don't need a rebuild.

### Run the pipeline

From your machine, with Docker running:

```bash
cd src/workflow
sh docker-shell.sh            # builds the small workflow image + opens a shell in it

python cli.py --pipeline      # Predict -> Score (about 15-25 min)
python cli.py --predict       # just Predict
python cli.py --score         # just Score, on eval/predictions/qwen_v4.csv (no GPU; checks the setup)
```

`docker-shell.sh` mounts the key from `../../../secrets/` and reads `WANDB_API_KEY` from the repo's `.env`. `cli.py` prints the run's output folder (`pipeline_runs/<run id>/`) and waits for the run to finish. Follow it in **Agent Platform → Pipelines** (display name `triage-pipeline-<run id>`). Click a step and choose **View logs** to see its output: the Predict log shows `... on cuda` and `predicted 150`, and the Score log shows the score tables. The scores also appear as a new run in the W&B project `ac215-triage`.

Check the outputs:

```bash
gcloud storage ls -r gs://ac215-triage-data/pipeline_runs/<run id>/
gcloud storage cat gs://ac215-triage-data/pipeline_runs/<run id>/scores.csv
```

The compiled pipelines (`src/workflow/*.yaml`) include the W&B key, so they are git-ignored.

### Trying another prompt, adapter or label set

Two settings at the top of `src/workflow/cli.py`:

| To… | Change | Rebuild the image? |
|---|---|---|
| use prompt v2 / v3 | `PREDICT_PROMPT = "prompts/prompt_v3.py"` (output `qwen_v3.csv`) | No |
| evaluate a fine-tuned LoRA adapter (from `train/submit_job.sh`) | `ADAPTER = f"{GCS_MOUNT}/train/runs/<run>/model"` plus the prompt it was trained with (output e.g. `qwen_v4_lora_n500.csv`) | No |
| score against updated hand labels | replace the files in `gs://ac215-triage-data/eval/` | No |
| use a new prompt file, a new label batch or changed eval code | edit `src/ingester/`, commit, rebuild, update `INGESTER_IMAGE` | **Yes** |

---

## Deploying to Cloud Run

The `api` and `frontend` containers run on Cloud Run in `us-east1`, next to the Cloud SQL instance. Their images are stored in Artifact Registry (`triage-artifact-repo`, in `us-central1`). The jobs (`ingester`, `llm-parser`, `embedder`, `patients`) aren't deployed; run them from your machine as described in [Loading trial data into Cloud SQL](#loading-trial-data-into-cloud-sql-shared-database).

- **Cloud SQL:** the API connects through Cloud Run's built-in Cloud SQL connection (`--add-cloudsql-instances`), so there's no `cloud-postgres` proxy container. `DB_HOST=/cloudsql/<connection name>` points `psycopg` at that connection's socket.
- **Login:** the API runs as the `triage-service-acc` service account. It needs the **Cloud SQL Client**, **Vertex AI User** and **Secret Manager Secret Accessor** roles. The JSON key in `../secrets/` isn't used on Cloud Run.
- **Password:** read from the `DB_PASSWORD` secret in Secret Manager.
- **Frontend:** runs the Vite dev server. It forwards `/api/...` to the API's Cloud Run URL (`API_URL`). `changeOrigin: true` in `vite.config.js` is required: Cloud Run routes by hostname, so without it the API calls get a 404.

### Which service to redeploy

Redeploy only the service whose code changed. Each one is built, pushed and deployed on its own.

| What changed | What to do |
|---|---|
| `src/api/` (code, `pyproject.toml`, `uv.lock`) | Rebuild, push and deploy `api` |
| `src/frontend/` (code, `package.json`, `vite.config.js`) | Rebuild, push and deploy `frontend` |
| Only a setting (env var, secret, memory, max instances) | `gcloud run services update`, no rebuild (see below) |
| Database contents (trials, criteria, embeddings, patients) | Nothing to redeploy: run the job locally against Cloud SQL |
| `src/ingester/`, `src/patients/`, `src/data-versioning/` | Nothing to redeploy: these don't run on Cloud Run |

Pushing an image to Artifact Registry doesn't update Cloud Run by itself. You also have to run `gcloud run deploy` with the new tag.

### Variables

Set these in your shell first. Use a new tag for every push (`v2`, `v3`, …) so it's always clear which version is running. Check the latest tag with the `list` command at the end.

```bash
PROJECT=ac215-triage
REGION=us-east1
REGISTRY=us-central1-docker.pkg.dev/$PROJECT/triage-artifact-repo
SQL_CONN=ac215-triage:us-east1:trial-matcher-postgres
SA=triage-service-acc@$PROJECT.iam.gserviceaccount.com
TAG=v2   # the new version you're pushing

gcloud config set project $PROJECT
gcloud auth configure-docker us-central1-docker.pkg.dev   # once per machine, lets docker push to the registry
```

### Redeploy the API

Always build with `--platform linux/amd64`. On an Apple Silicon Mac, a default build is arm64, and Cloud Run fails to start it ("exec format error").

```bash
docker build --platform linux/amd64 -t $REGISTRY/api:$TAG src/api
docker push $REGISTRY/api:$TAG

gcloud run deploy triage-api \
  --image=$REGISTRY/api:$TAG \
  --region=$REGION \
  --port=8000 \
  --service-account=$SA \
  --add-cloudsql-instances=$SQL_CONN \
  --set-env-vars="DB_HOST=/cloudsql/$SQL_CONN,DB_USER=postgres,DB_NAME=trials,GCP_PROJECT=$PROJECT,VERTEX_LOCATION=global" \
  --set-secrets="DB_PASSWORD=DB_PASSWORD:latest" \
  --memory=1Gi \
  --timeout=300 \
  --max-instances=2 \
  --allow-unauthenticated

# check it: 503 means the database or GCP check failed (is the Cloud SQL instance on?)
API_URL=$(gcloud run services describe triage-api --region=$REGION --format='value(status.url)')
curl $API_URL/health
```

The API's URL stays the same across redeploys, so the frontend doesn't need redeploying after an API change.

### Redeploy the frontend

```bash
API_URL=$(gcloud run services describe triage-api --region=$REGION --format='value(status.url)')

docker build --platform linux/amd64 -t $REGISTRY/frontend:$TAG src/frontend
docker push $REGISTRY/frontend:$TAG

gcloud run deploy triage-frontend \
  --image=$REGISTRY/frontend:$TAG \
  --region=$REGION \
  --port=3000 \
  --set-env-vars="API_URL=$API_URL" \
  --memory=1Gi \
  --max-instances=2 \
  --allow-unauthenticated

# the frontend's URL (open in a browser)
gcloud run services describe triage-frontend --region=$REGION --format='value(status.url)'
```

### Change a setting without rebuilding

```bash
# e.g. a different Gemini model for matching
gcloud run services update triage-api --region=$REGION --update-env-vars=MATCH_MODEL=<model>

# new DB password: add a version to the secret, then restart the API so it reads it
grep '^DB_PASSWORD=' .env | cut -d= -f2- | tr -d '"\n' | gcloud secrets versions add DB_PASSWORD --data-file=-
gcloud run services update triage-api --region=$REGION --update-secrets=DB_PASSWORD=DB_PASSWORD:latest
```

### Logs, versions and rollback

```bash
# logs
gcloud run services logs read triage-api --region=$REGION --limit=50
gcloud run services logs read triage-frontend --region=$REGION --limit=50

# image tags in Artifact Registry
gcloud artifacts docker images list $REGISTRY --include-tags

# roll back: deploy the previous tag (same command as above, with TAG=<old tag>), or send all
# traffic to an earlier revision
gcloud run revisions list --service=triage-api --region=$REGION
gcloud run services update-traffic triage-api --region=$REGION --to-revisions=<revision>=100
```

### Cost

- **Cloud Run:** scales to zero when idle, so it costs nothing between requests. `--max-instances=2` caps how many copies can run at once. That limits how fast a burst of requests to the public URL can run up the Gemini bill, but doesn't stop it.
- **Cloud SQL:** bills all the time while it's on, even when nothing connects. This is most of the cost. Stop it when you're done; see [Loading trial data into Cloud SQL](#loading-trial-data-into-cloud-sql-shared-database). While it's stopped, the deployed API's `/health` returns 503 and matching fails.
- **Artifact Registry:** billed for image storage. Delete old tags you no longer need.

## Credits

- Favicon (`src/frontend/public/favicon.png`): <a href="https://www.flaticon.com/free-icons/healthcare" title="healthcare icons">Healthcare icons created by Magnific - Flaticon</a>
