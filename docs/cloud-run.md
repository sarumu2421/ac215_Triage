# Deploying to Cloud Run (Artifact Registry + Cloud Run)

The `api` and `frontend` containers run on Cloud Run in `us-east1`, next to the Cloud SQL instance. Their images are stored in Artifact Registry (`triage-artifact-repo`, in `us-central1`). The jobs (`ingester`, `llm-parser`, `embedder`, `patients`) aren't deployed; run them from your machine as described in [Loading trial data into Cloud SQL](../README.md#loading-trial-data-into-cloud-sql-shared-database).

- **Cloud SQL:** the API connects through Cloud Run's built-in Cloud SQL connection (`--add-cloudsql-instances`), so there's no `cloud-postgres` proxy container. `DB_HOST=/cloudsql/<connection name>` points `psycopg` at that connection's socket.
- **Login:** the API runs as the `triage-service-acc` service account. It needs the **Cloud SQL Client**, **Vertex AI User** and **Secret Manager Secret Accessor** roles. The JSON key in `../secrets/` isn't used on Cloud Run.
- **Password:** read from the `DB_PASSWORD` secret in Secret Manager.
- **Frontend:** runs the Vite dev server. It forwards `/api/...` to the API's Cloud Run URL (`API_URL`). `changeOrigin: true` in `vite.config.js` is required: Cloud Run routes by hostname, so without it the API calls get a 404.

Every redeploy is three steps: **build** the image locally, **push** it to Artifact Registry, then **deploy** that image to Cloud Run.

In this section:
- [Which service to redeploy](#which-service-to-redeploy)
- [Variables](#variables) (set these first)
- [Redeploy the API to Cloud Run](#redeploy-the-api-to-cloud-run)
- [Redeploy the frontend to Cloud Run](#redeploy-the-frontend-to-cloud-run)
- [Change a setting without rebuilding](#change-a-setting-without-rebuilding)
- [Cloud Run logs](#cloud-run-logs)
- [Versions and rollback](#versions-and-rollback)
- [Cost](#cost)

## Which service to redeploy

Redeploy only the service whose code changed. Each one is built, pushed and deployed on its own.

| What changed | What to do |
|---|---|
| `src/api/` (code, `pyproject.toml`, `uv.lock`) | Rebuild, push and deploy `api` |
| `src/frontend/` (code, `package.json`, `vite.config.js`) | Rebuild, push and deploy `frontend` |
| Only a setting (env var, secret, memory, max instances) | `gcloud run services update`, no rebuild (see below) |
| Database contents (trials, criteria, embeddings, patients) | Nothing to redeploy: run the job locally against Cloud SQL |
| `src/ingester/`, `src/patients/`, `src/data-versioning/` | Nothing to redeploy: these don't run on Cloud Run |

Pushing an image to Artifact Registry doesn't update Cloud Run by itself. You also have to run `gcloud run deploy` with the new tag.

## Variables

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

## Redeploy the API to Cloud Run

Always build with `--platform linux/amd64`. On an Apple Silicon Mac, a default build is arm64, and Cloud Run fails to start it ("exec format error").

```bash
# 1. build the image
# --build-context: the api's tests need the ingester + patients schemas. SKIP_TESTS=1: the tests
# crash under x86 emulation on a mac - they run in ci (github actions) on every push instead
docker build --platform linux/amd64 --build-arg SKIP_TESTS=1 \
  --build-context ingester=src/ingester --build-context patients=src/patients \
  -t $REGISTRY/api:$TAG src/api
# 2. push it to Artifact Registry
docker push $REGISTRY/api:$TAG

# 3. deploy that image to Cloud Run
gcloud run deploy triage-api \
  --image=$REGISTRY/api:$TAG \
  --region=$REGION \
  --port=8000 \
  --service-account=$SA \
  --add-cloudsql-instances=$SQL_CONN \
  --set-env-vars="DB_HOST=/cloudsql/$SQL_CONN,DB_USER=postgres,DB_NAME=trials,GCP_PROJECT=$PROJECT,VERTEX_LOCATION=global,LLM_MODEL=Qwen/Qwen2.5-1.5B-Instruct+lora_n1500,LLM_PROMPT_VERSION=v4" \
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

## Redeploy the frontend to Cloud Run

```bash
API_URL=$(gcloud run services describe triage-api --region=$REGION --format='value(status.url)')

# 1. build the image
docker build --platform linux/amd64 -t $REGISTRY/frontend:$TAG src/frontend
# 2. push it to Artifact Registry
docker push $REGISTRY/frontend:$TAG

# 3. deploy that image to Cloud Run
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

## Change a setting without rebuilding

```bash
# e.g. a different Gemini model for matching
gcloud run services update triage-api --region=$REGION --update-env-vars=MATCH_MODEL=<model>

# new DB password: add a version to the secret, then restart the API so it reads it
grep '^DB_PASSWORD=' .env | cut -d= -f2- | tr -d '"\n' | gcloud secrets versions add DB_PASSWORD --data-file=-
gcloud run services update triage-api --region=$REGION --update-secrets=DB_PASSWORD=DB_PASSWORD:latest
```

## Cloud Run logs

These are the logs of the **deployed** `triage-api` and `triage-frontend` services on Cloud Run. For the containers running locally, use `docker compose logs -f api` instead.

Everything the Cloud Run containers print (the API's Python `logging` output, uvicorn's request lines, errors and tracebacks) goes to **Cloud Logging** automatically. Nothing needs to be set up.

**In the terminal:**

```bash
# the last 50 lines of the API (newest last)
gcloud run services logs read triage-api --region=$REGION --limit=50
gcloud run services logs read triage-frontend --region=$REGION --limit=50

# follow live while you send requests (Ctrl+C to stop; installs the log-streaming component on first use)
gcloud beta run services logs tail triage-api --region=$REGION

# search: one patient's matching run, or every rerank failure, in the last day
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="triage-api" AND textPayload:"V029"' \
  --freshness=1d --limit=100 --order=asc --format='value(timestamp,textPayload)'
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="triage-api" AND textPayload:"rerank failed"' \
  --freshness=1d --format='value(timestamp,textPayload)'

# requests that failed (HTTP 5xx), with their URL and how long they took
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="triage-api" AND httpRequest.status>=500' \
  --freshness=1d --format='table(timestamp,httpRequest.status,httpRequest.requestUrl,httpRequest.latency)'

# only one revision, e.g. right after a deploy
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.revision_name="<revision>"' --freshness=1h --limit=50
```

**In the console:** Cloud Run → `triage-api` → **Logs** tab shows the same lines with a search box. For filters like the ones above, open **Logging → Logs Explorer** and paste the part in quotes as the query.

**What to look for.** Each match prints one line per step, so a single request reads like the output of `try_match.py`:

```
matching patient V029 (k=50, model gemini-3.8-flash)
[1] retrieved 50 criteria from 31 trials + 20 trial profiles (9 new) in 1.2s ...
[2] 10 candidate trials by gemini rerank: ...
[3] inclusion check done in 21.4s: ...
[4] best pick: NCT05328258 (3.1s)
[5] final: NCT05328258 -> confirmed (8.7s) | total 41.0s
```

| Log line | Meaning |
|---|---|
| `[2] rerank failed, using fused order` | Gemini rerank errored; the request still worked, with the fused semantic + profile order |
| `[2] rerank scored N of M trials` | Gemini left some trials out of the rerank; they're placed after the scored ones |
| `no trial_embeddings table yet` | The profile search was skipped; run the embedder against Cloud SQL |
| `429` / `RESOURCE_EXHAUSTED` | Vertex rate limit; retried with backoff, so the request is just slower |
| Traceback with `connection` / `could not connect` | Cloud SQL is off, or the `/cloudsql/...` connection is wrong (`/health` returns 503 too) |
| `Container failed to start` / `exec format error` | The image was built for arm64; rebuild with `--platform linux/amd64` |

## Versions and rollback

```bash
# image tags in Artifact Registry
gcloud artifacts docker images list $REGISTRY --include-tags

# roll back: deploy the previous tag (same command as above, with TAG=<old tag>), or send all
# traffic to an earlier revision
gcloud run revisions list --service=triage-api --region=$REGION
gcloud run services update-traffic triage-api --region=$REGION --to-revisions=<revision>=100
```

## Cost

- **Cloud Run:** scales to zero when idle, so it costs nothing between requests. `--max-instances=2` caps how many copies can run at once. That limits how fast a burst of requests to the public URL can run up the Gemini bill, but doesn't stop it.
- **Cloud SQL:** bills all the time while it's on, even when nothing connects. This is most of the cost. Stop it when you're done; see [Loading trial data into Cloud SQL](../README.md#loading-trial-data-into-cloud-sql-shared-database). While it's stopped, the deployed API's `/health` returns 503 and matching fails.
- **Artifact Registry:** billed for image storage. Delete old tags you no longer need.
