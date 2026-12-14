# Replicating CI locally

Testing strategy, results and how to run each suite: main [README](../README.md#tests).

The same commands CI runs, from the repo root. Each job, what it checks and how to read failures: [docs/ci-cd.md](../docs/ci-cd.md) (§3, §10, §12).

```bash
# lint
uvx ruff@0.17.6 check src

# unit tests exactly like the build job: inside docker, fails under 85% coverage (any service)
docker build --build-arg COV_FAIL_UNDER=85 \
  --build-context ingester=src/ingester --build-context patients=src/patients \
  -t triage-api:ci src/api

# smoke + integration + e2e: the whole app in compose w a throwaway pgvector db (seeded),
# fake gemini and sign-in off (docker-compose.ci.yml). no cloud sql, no gemini cost.
# /health still fetches a google token, so a service account key must be at ../secrets/ci-key.json
COMPOSE="docker compose -f docker-compose.yaml -f docker-compose.ci.yml"
$COMPOSE up -d --build --wait api frontend
uvx --from playwright==1.65.2 playwright install chromium     # once
uvx --with pytest-playwright==0.10.0 --with playwright==1.65.2 pytest -v tests/smoke tests/integration tests/e2e
$COMPOSE down -v

# acceptance: validation patient V005 through the full RAG pipeline w real Cloud SQL + real Gemini
# (~15 gemini calls; Cloud SQL must be on; stop your dev api first, it uses the same port 8000)
export DB_PASSWORD=$(gcloud secrets versions access latest --secret=DB_PASSWORD --project=ac215-triage)
export GOOGLE_APPLICATION_CREDENTIALS=/secrets/<your key>.json \
       CLOUD_SQL_CONNECTION_NAME=ac215-triage:us-east1:trial-matcher-postgres GCP_PROJECT=ac215-triage
docker compose -f docker-compose.yaml -f docker-compose.acceptance.yml up -d --build --wait api cloud-postgres
python3 src/patients/eval_matching.py V005 --markdown report.md --fail-on-miss    # exit 0 = right match
docker compose -f docker-compose.yaml -f docker-compose.acceptance.yml down -v
```

- The acceptance run saves a JSON to `src/patients/eval_runs/`. Delete it if you don't want it committed.
- To score every validation patient instead of one, see [Scoring the matcher](../src/patients/README.md#scoring-the-matcher-eval_matchingpy).
