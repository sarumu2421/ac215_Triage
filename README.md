# ac215_Triage

Clinical-trial matching app. Fetches trials from ClinicalTrials.gov, splits and classifies their eligibility criteria, stores them in a Cloud SQL (Postgres) database, and serves them through an HTTP API. Synthetic patient data comes from Synthea.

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
    ├── synthea/            # one-off job: generate synthetic patients (placeholder)
    ├── database/           # schema.sql + migrations/ (currently empty)
    └── frontend/           # placeholder (Dockerfile, entrypoint, shell script are empty)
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

This starts `cloud-postgres`, then runs `synthea` and `ingester`. `api` waits until `ingester` exits successfully, so it never serves an empty database. If `ingester` fails, `api` does not start. `synthea` runs alongside the other services; nothing waits on it, because the ingester doesn't use its output.

### Individual commands

| Command | What it does |
|---|---|
| `docker compose up` | Starts only the app (`cloud-postgres` + `api`) and skips the data jobs |
| `docker compose up -d` | Same, detached |
| `docker compose run --rm ingester` | Runs the ingester job (loads data into the DB) |
| `docker compose run --rm synthea` | Runs Synthea (writes to `docker-volumes/data/`) |
| `docker compose run --rm ingester bash` | Opens a shell in the ingester container |
| `docker compose run --rm ingester python load_db.py NCT06234137` | Runs a specific ingester script |
| `docker compose run --rm api bash` | Opens a shell in the api container |
| `docker compose run --rm -e DEV=1 --service-ports api` | Runs the API with auto-reload on code changes |
| `docker compose ps` | Shows container status and health |
| `docker compose logs -f api` | Follows API logs |
| `docker compose down` | Stops and removes containers |

`ingester` and `synthea` are in the `jobs` profile, so plain `docker compose up` skips them, and `--profile jobs` includes them. `docker compose run <name>` always works, and it starts `cloud-postgres` first if a job depends on it.

### Checking the API

```bash
curl http://localhost:8000/          # {"message": "triage API placeholder"}
curl http://localhost:8000/health    # 200 if DB + GCP checks pass, 503 otherwise
```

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
- `trials_api.py` defines `GET /trials` and `GET /trials/{nct_id}`. It currently creates its own `FastAPI()` app and is **not mounted** into `app.py`, so these routes are not served yet.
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
- `main.py` (the default command) is still a placeholder. Run the individual scripts as shown in the table above.
- Mounts: `./secrets → /secrets`, `./src/ingester → /app`, `./docker-volumes/data → /data`.
- Dependencies: `requests`, `psycopg[binary]`. Dev: `pytest`, `pgserver`.

### `synthea`: synthetic patient generator (placeholder)

- `openjdk:17-slim` image that runs `java -jar synthea.jar`.
- **Not functional yet:** add `synthea.jar` (or build steps) to `src/synthea/`.
- Mounts: `./docker-volumes/data → /data` for output.

### Not yet added

- **frontend**: files exist but are empty, and the service is not in compose. When you add it, leave it **without** a profile and give it `depends_on: api: condition: service_healthy`. Then both `docker compose up` and `docker compose --profile jobs up` start it.
- **trainer**: will run on the GCP VM that is already set up, and will be added to compose later.

---

## How the Docker setup is structured

### Python Dockerfiles (`api`, `ingester`)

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
- **Profiles:** one-off jobs (`ingester`, `synthea`) use `profiles: ["jobs"]`, so `up` starts only long-running services.
- **Startup order:** `depends_on` with `condition: service_healthy`, so nothing connects to the DB before the proxy is ready. `api` also depends on `ingester` with `condition: service_completed_successfully` and `required: false`. That dependency applies only when the jobs profile is active and is ignored otherwise.
- **Healthchecks:** each long-running service has one, with `start_interval: 2s` for fast readiness during startup and `interval: 30s` after that.
- **Config:** values come from `.env`. Optional ones use `${VAR:-default}`.
- **Mounts:** `./secrets` is shared by every service that needs GCP. Source code is bind-mounted for live editing. Job output goes to `./docker-volumes/data`.

---

## Dependencies

Dependencies are managed with **uv** (`pyproject.toml` + `uv.lock`), not `requirements.txt`. The `requirements.txt` files in `api/` and `ingester/` are leftovers that the Dockerfiles do not read.

```bash
cd src/api        # or src/ingester
uv add <package>  # updates pyproject.toml and uv.lock
docker compose build api
```

---

## Tests

Tests run locally with uv. The `pgserver` dev dependency provides a throwaway local Postgres, so Cloud SQL is not needed:

```bash
cd src/api && uv run pytest
cd src/ingester && uv run pytest
```

---

## Troubleshooting

- **`cloud-postgres` stays unhealthy:** check `CLOUD_SQL_CONNECTION_NAME`, and check that `GOOGLE_APPLICATION_CREDENTIALS` matches the key's filename in `secrets/` (`/secrets/<filename>`). Run `docker compose logs cloud-postgres`.
- **`/health` returns 503:** the response body says whether the DB or the GCP check failed. Check `DB_PASSWORD`, `DB_NAME`, and `GCP_PROJECT`.
- **Build fails at `uv sync --locked`:** `uv.lock` is out of date. Run `uv lock` in that service directory.
- **Code changes not picked up by the API:** run with `-e DEV=1`, or restart with `docker compose restart api`.
