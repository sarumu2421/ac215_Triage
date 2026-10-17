# ac215_Triage

Clinical-trial matching app. Fetches trials from ClinicalTrials.gov, splits and classifies their eligibility criteria, stores them in a Cloud SQL (Postgres) database, and serves them through an HTTP API. Synthetic patients (generated with an LLM, `src/patients/chatgpt_patients.json`) are loaded into the same database.

All services run in Docker and are orchestrated with `docker compose`. This README is the single source of setup documentation for every service.

---

## Repository layout

```
ac215_Triage/
├── docker-compose.yaml     # all services, networking, env wiring
├── .env.example            # template for .env (copy and fill in)
├── .env                    # your local config (git-ignored)
├── secrets/                # GCP service-account key (git-ignored)
├── docker-volumes/data/    # shared data output (git-ignored, created on first run)
└── src/
    ├── api/                # FastAPI service (port 8000)
    ├── ingester/           # one-off job: fetch trials -> parse -> load into DB
    ├── patients/           # one-off job: load the synthetic patients into the DB
    ├── database/           # schema.sql + migrations/ (currently empty)
    └── frontend/           # React + Vite app (port 3000)
```

---

## Prerequisites

- Docker Desktop / Docker Engine **25+** (the healthchecks use `start_interval`) with Compose v2 (`docker compose`, not `docker-compose`)
- Access to the `ac215-triage` GCP project and a service-account JSON key
- Optional, for running tests locally: [uv](https://docs.astral.sh/uv/) **0.10.9** (the same version pinned in the Dockerfiles)

---

## First-time setup

1. **Add the GCP key.** Put the service-account JSON in `secrets/`:

   ```
   secrets/<your-key>.json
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
   | `DB_PASSWORD` | Postgres password | — (required) |
   | `DB_USER` | Postgres user | `postgres` |
   | `DB_NAME` | Database name | `trials` |
   | `DB_PORT` | Postgres port | `5432` |

   `DB_HOST` is not in `.env`. Compose sets it to `cloud-postgres` for every service that needs the database.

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

This starts `cloud-postgres`, then runs `patients`, `ingester` and `llm-parser`. `llm-parser` starts after `ingester` exits successfully. `api` waits until `ingester` exits successfully, so it never serves an empty database. `api` does not wait for `llm-parser`, because criteria without a Qwen result are served with empty `llm_types`/`llm_items`. If `ingester` fails, `api` does not start. `patients` loads the synthetic patients alongside the other jobs. Nothing waits on it; until it has run, the frontend's "Load synthetic patient" dropdown is empty.

### Individual commands

| Command | What it does |
|---|---|
| `docker compose up` | Starts only the app (`cloud-postgres` + `api`) and skips the data jobs |
| `docker compose up -d` | Same, detached |
| `docker compose run --rm ingester` | Runs the ingester job (loads data into the DB) |
| `docker compose run --rm llm-parser` | Runs Qwen over loaded criteria that have no result yet (fills `llm_criteria`) |
| `docker compose run --rm llm-parser python llm_parse.py NCT06234137` | Runs Qwen on one trial only |
| `docker compose run --rm patients` | Loads the synthetic patients from `src/patients/chatgpt_patients.json` into the `patients` table |
| `docker compose run --rm ingester bash` | Opens a shell in the ingester container |
| `docker compose run --rm ingester python load_db.py NCT06234137` | Runs a specific ingester script |
| `docker compose run --rm api bash` | Opens a shell in the api container |
| `docker compose run --rm -e DEV=1 --service-ports api` | Runs the API with auto-reload on code changes |
| `docker compose ps` | Shows container status and health |
| `docker compose logs -f api` | Follows API logs |
| `docker compose down` | Stops and removes containers |

`ingester`, `llm-parser` and `patients` are in the `jobs` profile, so plain `docker compose up` skips them, and `--profile jobs` includes them. `docker compose run <name>` always works, and it starts `cloud-postgres` first if a job depends on it.

### Running the jobs against a local Postgres (no Cloud SQL)

Start a throwaway Postgres on the host:

```bash
docker run --name ms2-demo --rm -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=trials -p 5432:5432 -d postgres:16
```

Then point a job at it. `--no-deps` skips `cloud-postgres`, and `-e` overrides the compose DB settings:

```bash
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres ingester
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres llm-parser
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

# 2. load trials + criteria (also applies schema.sql, adding any new columns/tables)
docker compose run --rm ingester

# 2b. load the synthetic patients (independent of the trials; run whenever the patient file changes)
docker compose run --rm patients

# 3. run Qwen on every criterion without a result yet (slow: CPU only in Docker)
docker compose run --rm llm-parser

# 4. optional: check through the API (criteria should have non-empty llm_types / llm_items)
docker compose up -d
curl http://localhost:8000/trials

# 5. stop the containers, then turn the instance off and confirm it says STOPPED
docker compose down
gcloud sql instances patch trial-matcher-postgres --project ac215-triage --activation-policy=NEVER
gcloud sql instances describe trial-matcher-postgres --project ac215-triage --format='value(state)'
```

Notes:

- `docker compose` connects with the service-account key in `secrets/`, not your `gcloud` login. `gcloud` is only needed to turn the instance on and off.
- Steps 2, 2b and 3 are safe to re-run or interrupt. The patient loader loads the whole file in one transaction, so either every patient loads or none do. The ingester saves each trial separately. `llm-parser` saves after every criterion and skips criteria that are already parsed, so it continues where it stopped.
- Run step 2 after any change to `schema.sql`. The API errors on a database that is missing new columns or tables.
- `docker compose down` only stops local containers. The instance keeps running (and billing) until step 5's `NEVER` command.
- To try the jobs without Cloud SQL, use a local Postgres instead (see above).

---

## Services

### `cloud-postgres`: Cloud SQL Auth Proxy

- Image: `gcr.io/cloud-sql-connectors/cloud-sql-proxy:2-alpine`. The `-alpine` variant is used because the healthcheck needs `wget`.
- Connects to the Cloud SQL instance in `$CLOUD_SQL_CONNECTION_NAME` using the key in `./secrets` (mounted read-only).
- Listens on `0.0.0.0`, so other containers reach the database at `cloud-postgres:5432`.
- Healthcheck: the proxy's built-in `/readiness` endpoint on port 9090. `api` and `ingester` wait for it to be healthy before starting.

### `api`: HTTP API

- FastAPI, served by `uvicorn app:app` on port **8000**.
- Endpoints in `app.py`: `GET /` (placeholder) and `GET /health` (checks the database connection and that GCP credentials match `GCP_PROJECT`).
- `trials_api.py` defines `GET /trials` and `GET /trials/{nct_id}`.
- `patients_api.py` defines `GET /patients`: every row of the `patients` table, as the full original record (same shape as `chatgpt_patients.json`). The frontend's patient dropdown uses it.
- Both are `APIRouter`s included into `app.py`.
- Mounts: `./secrets → /secrets`, `./src/api → /app`. Code edits show up in the container without rebuilding. Add `DEV=1` for auto-reload.
- Healthcheck: calls `/health` from inside the container.
- Dependencies: `fastapi`, `uvicorn[standard]`, `psycopg[binary]`, `google-auth[requests]`. Dev: `pytest`, `pgserver`, `httpx`.

### `ingester`: data ingestion job

- Pipeline scripts:
  - `fetch_trials.py`: pulls studies from the ClinicalTrials.gov v2 API (8 protocol modules)
  - `split_criteria.py`: splits eligibility text into individual inclusion/exclusion criteria
  - `classify_criteria.py`: multi-label keyword/regex tagging of criteria (negation, temporal, …)
  - `load_db.py`: applies `schema.sql` and loads a trial into Postgres (`python load_db.py <NCT_ID>`)
  - `stress_test.py`: runs the splitter over ~200 trials and flags suspicious splits
- `main.py` (the default command) fetches `MAX_RESULTS` breast-cancer trials and loads them. Each run also applies `schema.sql`, which adds new columns and tables (e.g. `trials.phase`, `llm_criteria`) to an existing database.
- Mounts: `./secrets → /secrets`, `./src/ingester → /app`, `./docker-volumes/data → /data`.
- Dependencies: `requests`, `psycopg[binary]`. Dev: `pytest`, `pgserver`.

### `llm-parser`: Qwen criterion parsing

- Same code and Dockerfile as `ingester`. It is built as its own image (`triage-llm-parser`) with the build arg `UV_SYNC_ARGS="--group llm"`, which adds `torch` and `transformers`. The plain ingester image stays small.
- Default command: `python llm_parse.py`. It parses every criterion in the DB that has no result for the current model and prompt version, and skips the rest.
- Mounts: same as `ingester`, plus `./docker-volumes/hf-cache → /home/app/.cache/huggingface`. The ~3 GB Qwen download happens only on the first run.
- Docker on a Mac has no GPU access, so the model runs on CPU in float32. That is much slower than running it natively with `mps` (see `docs/ms2-baseline.md`).

### `patients`: synthetic patient loader

- The patients were generated with an LLM (prompt in `src/patients/chatgpt_patients_prompt.md`) and saved as `src/patients/chatgpt_patients.json`: 100 patients, P001–P100. This replaces the earlier Synthea placeholder; we don't use Synthea.
- `load_patients.py` (the default command) applies `src/patients/schema.sql` and upserts every patient into the `patients` table. Re-running updates existing rows instead of duplicating them. To load a different file in the same format: `docker compose run --rm patients python load_patients.py <file>.json`.
- `patients` table: the fields matching filters on most (age, stage, ER/PR/HER2, ECOG, LVEF, ...) are their own columns. Nested data (treatment history, labs, metastases, surgeries, radiation) is `jsonb`. The full original record is also kept in `record`.
- Same Dockerfile template as `ingester` (Python + uv). Dependencies: `psycopg[binary]`. Dev: `pytest`, `pgserver`.
- Mounts: `./secrets → /secrets`, `./src/patients → /app`.

### `frontend`: web app

- React 18 + Vite dev server on port **3000** (http://localhost:3000). Pages follow the mockups from MS1: Patient Profile, Candidate Trials, Review Queue.
- **Patient Profile** is a form for the fields breast cancer trials check most often (demographics, stage, ER/PR/HER2, BRCA and tumor mutations, metastatic sites and CNS status, therapy history, labs, exclusion flags). A blank field means unknown and becomes `null` in the patient JSON. "Load synthetic patient" fills the form from the `patients` table in Cloud SQL, via the API's `GET /patients`. The table must have been loaded first (`docker compose run --rm patients`).
- `src/patient.js` converts between the form and patient JSON in the same shape as the synthetic patients, plus `tumor_genomics` and `flags`. **Candidate Trials** shows that JSON for now; matching and Review Queue aren't connected yet.
- No profile; waits for `api` to be healthy, so `docker compose up` starts it.
- The browser calls `/api/...` on port 3000, and the Vite dev server forwards it to the API (`API_URL`; compose sets `http://api:8000`, and `npm run dev` outside Docker defaults to `http://localhost:8000`). Same origin, so the API needs no CORS setup.
- Mounts: `./src/frontend → /app` (hot reload).
- Without Docker: `cd src/frontend && npm install && npm run dev`.

### Not yet added

- **trainer**: will run on the GCP VM that is already set up, and will be added to compose later.

---

## How the Docker setup is structured

### Python Dockerfiles (`api`, `ingester`, `patients`)

Both use the same template, so they stay consistent:

1. **Base:** `python:3.12-slim-bookworm`, pinned to a Debian release.
2. **Env:** `DEBIAN_FRONTEND=noninteractive`, `LANG=C.UTF-8`, `PYTHONUNBUFFERED=1` (so no logs are lost).
3. **uv:** copied from `ghcr.io/astral-sh/uv:0.10.9`, pinned to match local uv.
   - `UV_LINK_MODE=copy`, `UV_COMPILE_BYTECODE=1`
   - `UV_PROJECT_ENVIRONMENT=/.venv`: the venv lives **outside `/app`**, so the compose code mount (`./src/<svc>:/app`) doesn't hide installed packages.
4. **Security:** `apt-get upgrade`, apt cache removed, and the app runs as a non-root `app` user (uid 1000).
5. **Layer caching:** `pyproject.toml` + `uv.lock` are copied first, then `uv sync --locked --no-dev` runs with a BuildKit cache mount. Dependencies are reinstalled only when the lockfile changes. `--locked` fails the build if `uv.lock` is out of date.
6. **Source:** copied last.
7. **Entrypoint:** `docker-entrypoint.sh`.

### Entrypoint scripts

Every `docker-entrypoint.sh` follows the same pattern:

```bash
set -e
echo "Container is running!!!"
if [ $# -gt 0 ]; then exec "$@"; fi   # pass-through: `docker compose run <svc> bash`
exec <default command>                 # api: uvicorn (reload if DEV=1); ingester: python main.py
```

`exec` makes the process PID 1, so it receives stop signals from Docker directly.

### Compose conventions

- **Names:** images are `triage-<service>`, containers are `triage-<service>`, and the network is `triage-network`.
- **Profiles:** one-off jobs (`ingester`, `llm-parser`, `patients`) use `profiles: ["jobs"]`, so `up` starts only long-running services.
- **Startup order:** `depends_on` with `condition: service_healthy`, so nothing connects to the DB before the proxy is ready. `api` also depends on `ingester` with `condition: service_completed_successfully` and `required: false`. That dependency applies only when the jobs profile is active and is ignored otherwise.
- **Healthchecks:** each long-running service has one, with `start_interval: 2s` for fast readiness during startup and `interval: 30s` after that.
- **Config:** values come from `.env`. Optional ones use `${VAR:-default}`.
- **Mounts:** `./secrets` is shared by every service that needs GCP. Source code is bind-mounted for live editing. Job output goes to `./docker-volumes/data`.

---

## Dependencies

Dependencies are managed with **uv** (`pyproject.toml` + `uv.lock`), not `requirements.txt`. The `requirements.txt` files in `api/` and `ingester/` are leftovers that the Dockerfiles do not read.

```bash
cd src/api        # or src/ingester, src/patients
uv add <package>  # updates pyproject.toml and uv.lock
docker compose build api
```

---

## Tests

Tests run locally with uv. The `pgserver` dev dependency provides a throwaway local Postgres, so Cloud SQL is not needed:

```bash
cd src/api && uv run pytest
cd src/ingester && uv run pytest
cd src/patients && uv run pytest
```

---

## Troubleshooting

- **`cloud-postgres` stays unhealthy:** check that the instance is on (`RUNNABLE`), check `CLOUD_SQL_CONNECTION_NAME`, and check that `GOOGLE_APPLICATION_CREDENTIALS` matches the key's filename in `secrets/` (`/secrets/<filename>`). Run `docker compose logs cloud-postgres`. If the logs say "ready for new connections" but the container is still unhealthy, make sure the healthcheck uses `127.0.0.1`, not `localhost`. In the alpine image `localhost` resolves to IPv6 `::1`, which the proxy's health server doesn't listen on.
- **`gcloud`: "no instance found … or you are not authorized":** `gcloud` is logged in as an account without access to the project. Run `gcloud auth list` to check, then `gcloud auth login` with your course account. Switch back later with `gcloud config set account <email>`.
- **`gcloud`: "must be set to a valid project ID":** the project ID has quote marks around it, e.g. when copied from `.env` (`GCP_PROJECT="ac215-triage"`). Pass it without quotes: `--project ac215-triage`.
- **`/health` returns 503:** the response body says whether the DB or the GCP check failed. Check `DB_PASSWORD`, `DB_NAME`, and `GCP_PROJECT`.
- **Build fails at `uv sync --locked`:** `uv.lock` is out of date. Run `uv lock` in that service directory.
- **Code changes not picked up by the API:** run with `-e DEV=1`, or restart with `docker compose restart api`.
