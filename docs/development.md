# Development reference

Compose commands, how the Docker setup is built, running code outside Docker, dependencies and common errors. Setup and running: main [README](../README.md).

## Individual commands

| Command | What it does |
|---|---|
| `docker compose up` | Starts only the app (`cloud-postgres` + `api` + `frontend`) and skips the data jobs |
| `docker compose up -d` | Same, detached |
| `docker compose run --rm ingester` | Runs the ingester job: loads trials from the versioned snapshot in `data/ctgov/` into the DB (10 by default; see `MAX_TRIALS`) |
| `docker compose run --rm -e MAX_TRIALS=all ingester` | Same, loading every trial in the snapshot (~45 min against Cloud SQL) |
| `docker compose run --rm data-versioning dvc pull` | Downloads the versioned datasets (trial snapshot, synthetic patients) from GCS into `data/` (see [Data versioning](../README.md#data-versioning)) |
| `docker compose run --rm llm-parser` | Runs Qwen over loaded criteria that have no result yet (fills `llm_criteria`) |
| `docker compose run --rm llm-parser python llm_parse.py NCT06234137` | Runs Qwen on one trial only |
| `docker compose run --rm --no-deps embedder` | Embeds loaded inclusion criteria that have no embedding yet with Gemini (fills `criterion_embeddings`), plus one profile per trial (title + conditions + brief summary, fills `trial_embeddings`). Needs `cloud-postgres` already running (`docker compose up -d cloud-postgres`); without `--no-deps` it re-runs the ingester first |
| `docker compose run --rm patients` | Loads the synthetic patients from `data/patients/chatgpt_patients.json` into the `patients` table (run `docker compose run --rm data-versioning dvc pull` first) |
| `docker compose run --rm ingester bash` | Opens a shell in the ingester container |
| `docker compose run --rm ingester python load_db.py NCT06234137` | Runs a specific ingester script |
| `docker compose run --rm api bash` | Opens a shell in the api container |
| `docker compose run --rm -e DEV=1 --service-ports api` | Runs the API with auto-reload on code changes |
| `docker compose ps` | Shows container status and health |
| `docker compose logs -f api` | Follows API logs |
| `docker compose down` | Stops and removes containers |

`ingester`, `llm-parser`, `embedder` and `patients` are in the `jobs` profile, so plain `docker compose up` skips them, and `--profile jobs` includes them. `docker compose run <name>` always works, and it starts `cloud-postgres` first if a job depends on it.

## Running the jobs against a local Postgres (no Cloud SQL)

Start a throwaway Postgres on the host:

```bash
docker run --name triage-local-pg --rm -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=trials -p 5432:5432 -d pgvector/pgvector:pg16
```

`pgvector/pgvector:pg16` is Postgres 16 with the pgvector extension, which `embedder` needs. A plain `postgres:16` works for every job except `embedder`.

Then point a job at it. `--no-deps` skips `cloud-postgres`, and `-e` overrides the compose DB settings:

```bash
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres ingester
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres llm-parser
docker compose run --rm --no-deps -e DB_HOST=host.docker.internal -e DB_PASSWORD=postgres embedder
```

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
- **`frontend`:** multi-stage. `base`: `node:22-bookworm-slim` as the non-root `node` user (uid 1000); `package.json` + `package-lock.json` are copied first and installed with `npm ci` (exact lockfile versions), then the source. `dev`: runs the Vite dev server (what `docker-compose.yaml` builds with `target: dev`). `test`: `npm test` (fails under 85% coverage). `build`: `npm run build` → `dist/`, only after the tests pass. `prod` (the default, used by CI and GKE): `nginxinc/nginx-unprivileged:1.27-alpine` (uid 101) with only `dist/` and the config in `src/frontend/nginx/`: SPA routing, long caching for `/assets/`, security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), and `40-triage-config.sh`, which writes `/config.js` and the optional `/api/` proxy at startup. **Never deploy the `dev` stage**: the Vite dev server is not meant to be public (that's how the Dec 11 incident happened).
  - Dev stage: compose bind-mounts `./src/frontend` at `/app` and adds an anonymous volume at `/app/node_modules`, so the image's installed packages aren't hidden by the mount. `CHOKIDAR_USEPOLLING=true` makes hot reload work across the Docker Desktop mount on a Mac.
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
| `frontend` | `npm run dev` (`dev` stage); the `prod` stage runs nginx instead |
| `data-versioning` | `/bin/bash`. Before that it marks `/app` as a safe git directory and prints which GCP login DVC will use |

`exec` makes the process PID 1, so it receives stop signals from Docker directly.

### Compose conventions

- **Names:** images are `triage-<service>`, containers are `triage-<service>`, and the network is `triage-network`.
- **Profiles:** one-off jobs (`ingester`, `llm-parser`, `embedder`, `patients`) use `profiles: ["jobs"]`, so `up` starts only long-running services. `data-versioning` uses `profiles: ["tools"]` and only runs with `docker compose run`.
- **Startup order:** `depends_on` with `condition: service_healthy`, so nothing connects to the DB before the proxy is ready. `api` also depends on `ingester` with `condition: service_completed_successfully` and `required: false`. That dependency applies only when the jobs profile is active and is ignored otherwise.
- **Healthchecks:** `cloud-postgres` and `api` have one (`frontend` doesn't), with `start_interval: 2s` for fast readiness during startup and `interval: 30s` after that.
- **Config:** values come from `.env`. Optional ones use `${VAR:-default}`.
- **Mounts:** `../secrets` (next to the repo) is shared by every service that needs GCP. Source code is bind-mounted for live editing. `./docker-volumes/hf-cache` keeps the Qwen download for `llm-parser`.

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

## Troubleshooting

- **`cloud-postgres` stays unhealthy:** check that the instance is on (`RUNNABLE`), check `CLOUD_SQL_CONNECTION_NAME`, and check that `GOOGLE_APPLICATION_CREDENTIALS` matches the key's filename in `../secrets/` (`/secrets/<filename>`). Run `docker compose logs cloud-postgres`. If the logs say "ready for new connections" but the container is still unhealthy, make sure the healthcheck uses `127.0.0.1`, not `localhost`. In the alpine image `localhost` resolves to IPv6 `::1`, which the proxy's health server doesn't listen on.
- **`gcloud`: "no instance found … or you are not authorized":** `gcloud` is logged in as an account without access to the project. Run `gcloud auth list` to check, then `gcloud auth login` with your course account. Switch back later with `gcloud config set account <email>`.
- **`gcloud`: "must be set to a valid project ID":** the project ID has quote marks around it, e.g. when copied from `.env` (`GCP_PROJECT="ac215-triage"`). Pass it without quotes: `--project ac215-triage`.
- **`embedder`: `403 PERMISSION_DENIED … aiplatform.endpoints.predict`:** the service account is missing the **Agent Platform User** role, or it was just added; new roles can take a minute or two to take effect.
- **`embedder`: `extension "vector" is not available`:** the database has no pgvector. Locally, run Postgres from `pgvector/pgvector:pg16` instead of `postgres:16`. Cloud SQL has pgvector built in.
- **`/health` returns 503:** the response body says whether the DB or the GCP check failed. Check `DB_PASSWORD`, `DB_NAME`, and `GCP_PROJECT`.
- **Build fails at `uv sync --locked`:** `uv.lock` is out of date. Run `uv lock` in that service directory.
- **Code changes not picked up by the API:** run with `-e DEV=1`, or restart with `docker compose restart api`.
