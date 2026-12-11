# CI/CD reference

How code gets from a feature branch to the running app on GKE: what runs, when, with which credentials, and what to do when something breaks.

Two GitHub Actions workflows do the work:

| Workflow | File | Runs on | Job |
|---|---|---|---|
| **CI** | `.github/workflows/ci.yml` | every push to every branch except `deploy`, plus the Run workflow button | Lint, unit tests, Docker builds, smoke, integration and e2e tests, acceptance test, and (on `integrate`) pushing images to Artifact Registry |
| **Deploy** | `.github/workflows/deploy.yml` | every push to `deploy`, plus the Run workflow button | `pulumi up`: rolls the newest images out on GKE |

CI never deploys and Deploy never builds or tests. The only thing passing from one to the other is the `latest` tag in Artifact Registry.

---

## Contents

1. [The big picture](#1-the-big-picture)
2. [Branches and what triggers what](#2-branches-and-what-triggers-what)
3. [CI workflow, job by job](#3-ci-workflow-job-by-job)
4. [The four kinds of tests](#4-the-four-kinds-of-tests)
5. [Images, tags and versions](#5-images-tags-and-versions)
6. [Deploy workflow](#6-deploy-workflow)
7. [What Pulumi deploys](#7-what-pulumi-deploys)
8. [Credentials: service accounts and secrets](#8-credentials-service-accounts-and-secrets)
9. [Everyday procedures](#9-everyday-procedures)
10. [Running each piece locally](#10-running-each-piece-locally)
11. [Where to find results](#11-where-to-find-results)
12. [Troubleshooting](#12-troubleshooting)
13. [Cost](#13-cost)
14. [File map](#14-file-map)

---

## 1. The big picture

```
 feature branch ──PR──► main ──merge──► integrate ─────────────────────────────► deploy
        │                 │                 │                                       │
        ▼                 ▼                 ▼                                       ▼
    ci.yml            ci.yml            ci.yml                                  deploy.yml
    lint              lint              lint                                    pulumi up:
    build + unit      build + unit      build + unit                            look up api:latest
    smoke             smoke             smoke                                   + frontend:latest,
    integration       integration       integration                             roll them out on
    e2e               e2e               e2e                                     GKE Autopilot
                                        acceptance (non-blocking)
                                        push images ──► Artifact Registry
                                                        api:<sha>  api:latest
                                                        frontend:<sha> ...
```

- Feature branches and `main` get the full test suite, but nothing leaves GitHub.
- `integrate` gets the same tests, plus a real-world acceptance test, and then publishes the images.
- `deploy` only deploys. Its images were already tested when they were built on `integrate`.

All merges are done by hand. Nothing moves to the next branch automatically.

---

## 2. Branches and what triggers what

| Branch | What it's for | `ci.yml` | `deploy.yml` |
|---|---|---|---|
| feature branches (e.g. `ashas-branch`) | Day-to-day work | lint, build, smoke/integration/e2e | no |
| `main` | Reviewed code (PRs land here) | lint, build, smoke/integration/e2e | no |
| `integrate` | Candidate release: build the images that may ship | everything above, plus **acceptance** and **push** | no |
| `deploy` | What's live on GKE | **doesn't run** (`branches-ignore: [deploy]`) | yes |

The trigger blocks:

```yaml
# ci.yml
on:
  push:
    branches-ignore:
      - deploy
  workflow_dispatch:

# deploy.yml
on:
  push:
    branches: [deploy]
  workflow_dispatch:
```

**The Run workflow button** (`workflow_dispatch`): Actions tab → pick the workflow → Run workflow → choose a branch.
- For **CI**, a manual run also runs `acceptance` and `push`, on any branch. A manual CI run on a feature branch therefore pushes images and moves `latest`. Do this only on purpose.
- For **Deploy**, it redeploys without a new commit, e.g. after the cluster was destroyed and recreated, or after a rollback pin.

---

## 3. CI workflow, job by job

```
lint ───────────────────────────────────────┐
build (matrix: api, ingester, patients,     ├──► push (matrix: 4 services)   [integrate / button only]
       frontend) ──► smoke + integration    │
                    + e2e ──────────────────┘
              └────► acceptance                                          [integrate / button only,
                                                                          non-blocking]
```

`push` waits for `lint`, `build` and `smoke`. It does **not** wait for `acceptance`.

### 3.1 `lint`

- `uvx ruff@0.17.6 check src`: the Python linter, with rules in `ruff.toml` (B008 is off because FastAPI's `Body(...)` defaults need it).
- The ruff version is pinned so CI and your laptop give the same answer.
- No dependencies on other jobs. It runs in parallel with `build`.

### 3.2 `build` (one job per service)

A matrix over `api`, `ingester`, `patients` and `frontend`, with `fail-fast: false`, so one failing service doesn't cancel the others and you see every failure in one run.

```bash
docker build --progress=plain \
  --build-arg COV_FAIL_UNDER=<min_cov> \
  --build-context ingester=src/ingester \
  --build-context patients=src/patients \
  -t triage-<service>:ci src/<service>
```

**The unit tests run inside the build.** Each Python Dockerfile has three stages:

1. `base`: dependencies only (`uv sync --locked --no-dev`). The build fails if `uv.lock` is out of date.
2. `test`: adds dev dependencies (pytest, pytest-cov, pgserver for a throwaway Postgres) and runs
   `pytest -q --cov=. --cov-report=term --cov-fail-under=$COV_FAIL_UNDER`, then writes the marker file `/tmp/tests-passed`.
3. Final image: copies `/tmp/tests-passed` from the test stage. Docker therefore can't skip the test stage, and a failed test fails the build.

The **frontend** Dockerfile has the same idea in more stages (`base` → `dev` → `test` → `build` → `prod`): after `npm ci` the `test` stage runs `npm test` (vitest unit + component tests with v8 coverage, in a fake browser DOM via jsdom). A failing test or coverage under `COV_FAIL_UNDER` fails the build, the same as pytest in the Python images. `SKIP_TESTS=1` skips it the same way. The `build` stage copies the test marker, then runs `vite build`, and the final `prod` stage is nginx serving only the built files (no Node, no dev server). That production image is what CI tests and pushes.

**Coverage minimums** (`min_cov` in the matrix):

| Service | Minimum | Where its tests are |
|---|---|---|
| api | 85% | `src/api/tests/` (includes `test_auth.py` for sign-in) |
| ingester | 85% | `src/ingester/tests/` |
| patients | 85% | `src/patients/tests/` (uses `sample_patients.json`, no `dvc pull`) |
| frontend | 85% (lines, statements, functions and branches) | `src/frontend/src/tests/` (vitest) |

Every service must reach 85%: a build fails if any test fails **or** coverage is under the minimum. The coverage table is printed in the build step's log. Nothing else is saved (see [§11](#11-where-to-find-results)).

**Extra build contexts:** the API's database tests build their tables from `src/ingester/schema.sql`, `embeddings_schema.sql` and `src/patients/schema.sql`. Those folders are outside `src/api`, so they come in as named build contexts (`--build-context` in CI, `additional_contexts` in compose).

**`SKIP_TESTS=1`** skips the test stage. It's used when the tests have already run on this exact commit (the `push` job and both compose overlays), and for `--platform linux/amd64` builds on a Mac, where x86 emulation crashes pgserver's Postgres.

### 3.3 `smoke + integration + e2e`

Starts the whole app in Docker, with nothing in the cloud except a login check, and runs three test suites against it.

```bash
COMPOSE="docker compose -f docker-compose.yaml -f docker-compose.ci.yml"
$COMPOSE up -d --build --wait api frontend
uvx --from playwright==1.65.2 playwright install --with-deps chromium
uvx --with pytest-playwright==0.10.0 --with playwright==1.65.2 \
    pytest -v tests/smoke tests/integration tests/e2e
```

`docker-compose.ci.yml` is layered on top of the normal compose file and changes:

| Service | Normal (`docker-compose.yaml`) | In CI (`docker-compose.ci.yml`) |
|---|---|---|
| `cloud-postgres` | Cloud SQL Auth Proxy to the real Cloud SQL | `pgvector/pgvector:pg17` throwaway database, created from the real schemas plus `tests/smoke/seed.sql` and `tests/integration/seed.sql`. Same service name, so the API's `DB_HOST` is unchanged |
| `api` | Code folder mounted, real Gemini, sign-in required | No code mount (runs the code in the image), `SKIP_TESTS=1`, `GOOGLE_VERTEX_BASE_URL=http://fake-gemini:8080/`, `AUTH_DISABLED=1` |
| `fake-gemini` | n/a | `tests/integration/fake_gemini.py`, standard library only. Answers `embedContent` with a fixed vector, and `generateContent` with JSON in whatever schema the API asked for |
| `frontend` | `dev` stage (Vite dev server), code folder mounted, login page | `prod` stage (nginx, the image that gets deployed), no mounts, `API_URL` turns on its `/api/` proxy, `VITE_AUTH_DISABLED=1` (no login page) |

It also uses its own compose project name (`triage-ci`) and network, so it can run next to your normal dev containers.

**Why sign-in is off:** the API requires a Firebase login token on every route except `/` and `/health` (`src/api/auth.py`). The whole-app tests can't log in to Firebase, so `AUTH_DISABLED=1` makes every caller `dev-user`, and `VITE_AUTH_DISABLED=1` skips the frontend's login page. Sign-in itself is covered by the API's unit tests (`test_auth.py`) and the frontend's (`AuthGate.test.jsx`, `Login.test.jsx`). `AUTH_DISABLED` is never set on the deployed app.

**Why there's a GCP key at all:** `/health` checks that the service account can fetch a Google token. The job writes the `GCP_CI_KEY` secret to `../secrets/ci-key.json`, which is mounted into the API container. Fetching a token is free, and no Gemini calls are made.

**On failure**, the job prints every container's logs and the body of `/health`, which says whether the database or the GCP check failed. `$COMPOSE down -v` always runs at the end.

### 3.4 `acceptance` (non-blocking)

The full RAG pipeline **for real**, on **one** validation patient: the API built from this commit, the real Cloud SQL database, and real Gemini on Vertex AI. It's scored the same way as the full evaluation (`src/patients/eval_matching.py`).

| | |
|---|---|
| When | Push to `integrate`, or the Run workflow button. Not on feature branches or `main` |
| Patient | `V005` (`PATIENT:` in the job's `env`). It was matched right and ranked 1st in every full eval run so far, so a miss means something changed rather than noise |
| Expected trial | `NCT03321045` (from `src/patients/validation_matches.txt`) |
| Duration | About 4–5 minutes of matching, plus the image build. Timeout 20 min |
| Cost | About 15 Gemini calls per run |
| Non-blocking | `continue-on-error: true` on the job, and `push` doesn't list it in `needs` |

Steps:

1. Log in as `github-ci` with the `GCP_CI_KEY` secret, and write the same key to `../secrets/ci-key.json` for the containers.
2. Read `DB_PASSWORD` from Secret Manager and mask it in the logs (`::add-mask::`).
3. Start the API and the Cloud SQL proxy:
   ```bash
   docker compose -f docker-compose.yaml -f docker-compose.acceptance.yml up -d --build --wait api cloud-postgres
   ```
   `GOOGLE_APPLICATION_CREDENTIALS=/secrets/ci-key.json` is set inline on this command, because the auth step exports its own value (a path on the runner, not inside the container).
4. `python3 src/patients/eval_matching.py V005 --markdown acceptance.md --fail-on-miss`
5. Append `acceptance.md` to the run's summary page. If the match step failed, add a `::warning::` annotation.
6. On failure, print the container logs. Always run `down -v` at the end.

`docker-compose.acceptance.yml` fakes no service. It gives the containers their own names (project `triage-acceptance`), removes the code mount, sets `SKIP_TESTS=1`, and sets `AUTH_DISABLED=1`, because `eval_matching.py` calls `GET /patients/{id}/match` without a Firebase login. That applies only to this throwaway container.

**What counts as a pass:** `--fail-on-miss` exits 1 unless every patient's confirmed match is one of its expected trials. Errors count as misses. A pick **outside the 30-trial pool** also counts as a miss here, even though the full eval reports such picks as "can't score".

**When it goes red, it means one of these:**

| What you see | Likely cause |
|---|---|
| `❌ wrong` or `outside the pool` in the summary table | A real change in matching quality: retrieval, rerank, prompts, or model. Open the folded step-by-step section to see which step lost the trial |
| "didn't run (the api never started)" | Cloud SQL is stopped, `github-ci` lacks a role, or `/health` failed. Check the container logs printed at the end of the job |
| `401: sign in required` for the patient | `AUTH_DISABLED: "1"` is missing from `docker-compose.acceptance.yml` |
| `403` / `PERMISSION_DENIED` in the logs | `github-ci` is missing Cloud SQL Client, Vertex AI User, or access to the `DB_PASSWORD` secret (see [§8](#8-credentials-service-accounts-and-secrets)) |
| `429` / `RESOURCE_EXHAUSTED` | Vertex AI rate limit. Re-run the job |

None of these block `push` or a deploy.

### 3.5 `push` (one job per service)

Runs only when `github.ref == 'refs/heads/integrate'` or the run was started with the button, and only after `lint`, `build` and `smoke` pass.

```bash
gcloud auth configure-docker us-central1-docker.pkg.dev --quiet
TAG=${GITHUB_SHA::7}
IMG=us-central1-docker.pkg.dev/ac215-triage/triage-artifact-repo/<service>
docker build --build-arg SKIP_TESTS=1 \
  --build-context ingester=src/ingester --build-context patients=src/patients \
  -t $IMG:$TAG -t $IMG:latest src/<service>
docker push --all-tags $IMG
```

All four images are pushed (`api`, `ingester`, `patients`, `frontend`). Only `api` and `frontend` are deployed to GKE. `ingester` and `patients` are one-off jobs.

---

## 4. The four kinds of tests

| Level | Where | What runs | Database | Gemini | Blocks? |
|---|---|---|---|---|---|
| **Unit** | `src/*/tests/`, `src/frontend/src/tests/` | One service's functions inside `docker build`. For the frontend: React pages rendered in jsdom and clicked through with Testing Library (see [§4.1](#41-frontend-tests)) | pgserver (throwaway, inside the build). Frontend: none, `fetch` is faked | Mocked in Python. Frontend: none | Yes |
| **Smoke** | `tests/smoke/` | The containers start and reach each other: `/health`, trials and patients come from the DB, the frontend serves its page and reaches the API | `pgvector` container + seed | `/health` login only | Yes |
| **Integration** | `tests/integration/` | Services and data working together: trial detail with criteria, retrieval using embeddings + the age filter, matching a stored patient end to end, 404s, frontend → API proxy | `pgvector` container + seed | `fake_gemini.py` | Yes |
| **E2E (system)** | `tests/e2e/` | A real Chromium browser (Playwright) clicks through the site: the homepage leads to each step and its background blends while scrolling, a synthetic patient gets matched, criteria verdicts are shown, an empty form says what's missing | Same as integration | `fake_gemini.py` | Yes |
| **Acceptance** | `ci.yml` job + `src/patients/eval_matching.py` | Full RAG pipeline on validation patient V005, scored against the answer key | **Real Cloud SQL** | **Real Gemini** | **No** |

The smoke, integration and e2e tests run with sign-in off (see [§3.3](#33-smoke--integration--e2e)). The four blocking levels are deterministic: same answer every run, no cloud cost. Acceptance is the only one that checks whether the matching is actually *good*, which is why it uses real services and why it doesn't block.

### 4.1 Frontend tests

The frontend is tested at two levels: vitest during the `build frontend` job, and Playwright in the `smoke + integration + e2e` job.

**Unit + component (vitest, `src/frontend/src/tests/`):**

| File | Covers |
|---|---|
| `App.test.jsx` | The whole app: homepage, navigation, Candidate Trials (progress bar, results, errors, no match), Review Queue |
| `PatientProfile.test.jsx` | The patient form: loading a patient, required fields, saving |
| `AuthGate.test.jsx`, `Login.test.jsx`, `AccountMenu.test.jsx` | Sign-in, sign-out and the account menu |
| `api.test.js`, `patient.test.js`, `review.test.js` | API calls, form ↔ patient JSON, review-queue rules |

**Homepage tests** (added with the homepage, `src/frontend/src/Home.jsx`):

| Test | Where | Checks |
|---|---|---|
| `opens on the homepage, whose buttons lead to each step and the wordmark leads back` | `App.test.jsx` | The app opens on the homepage with its description. "Open Candidate Trials", the Review Queue card and "Start with a patient" open each page, and the "Triage" wordmark comes back |
| `homepage section dots jump to their section` | `App.test.jsx` | The dots on the right edge and "See how it works" scroll to their section, centred in the window |
| `test_homepage_leads_to_each_step` | `tests/e2e/test_e2e.py` | The same navigation in a real browser |
| `test_homepage_background_blends_while_scrolling` | `tests/e2e/test_e2e.py` | The scroll effect really runs: the background is white at the top and turns dark once the closing section is in view |

Because the site now opens on the homepage, the existing e2e tests open Patient Profile from the top bar first (`open_profile()` in `test_e2e.py`), and the AuthGate tests expect the homepage after sign-in.

---

## 5. Images, tags and versions

**Registry:** `us-central1-docker.pkg.dev/ac215-triage/triage-artifact-repo/<service>`

Every push from `integrate` creates two tags on the same image:

| Tag | Example | Meaning |
|---|---|---|
| `<sha>` | `api:907d5d2` | The first 7 characters of the commit (same as `git rev-parse --short`). Permanent |
| `latest` | `api:latest` | Moves to the newest build on every push. This is what Deploy picks up |

**How the version reaches the running app:**

```
commit 907d5d2 on integrate
  └─ push job tags api:907d5d2 + api:latest
       └─ Deploy (pulumi) looks up api:latest
            ├─ image = ...api@sha256:<digest>     (deployed by digest, not by tag)
            └─ version = the image's other tag = "907d5d2"
                 ├─ pod label  app.kubernetes.io/version=907d5d2
                 ├─ env var    APP_VERSION=907d5d2  →  GET /api/health returns "version": "907d5d2"
                 └─ stack outputs api_version / frontend_version (shown in the Deploy run summary)
```

- **Why by digest?** If the pod spec said `api:latest`, a new build wouldn't change the spec, so Kubernetes would never roll out new pods. The digest changes with every build, so every new image is a real rollout.
- The version is **looked up, not stored**. Nothing in the repo records "the current version". Artifact Registry's `latest` tag is the single source of truth, and Pulumi state records what was last deployed.
- Outside GKE (local, Cloud Run), `APP_VERSION` isn't set, so `/health` reports `"version": "dev"`.

**Check what's live:**

```bash
curl -s https://<domain>/api/health               # "version": "<sha>"  (open route, no login; wakes the api if it's at 0)
cd deploy && pulumi stack output api_version       # what Pulumi last deployed
kubectl get pods -L app.kubernetes.io/version      # the label on each running pod
gcloud artifacts docker images list us-central1-docker.pkg.dev/ac215-triage/triage-artifact-repo/api \
  --include-tags --sort-by=~UPDATE_TIME --limit=5  # which sha "latest" is on
```

---

## 6. Deploy workflow

`.github/workflows/deploy.yml`, a single job:

1. `actions/checkout@v7`
2. `astral-sh/setup-uv@v10.4.0`: Pulumi runs `deploy/__main__.py` with uv (`runtime.options.toolchain: uv` in `Pulumi.yaml`).
3. `google-github-actions/auth@v3` with `GCP_DEPLOY_KEY`: logs in as `triage-deploy`.
4. `google-github-actions/setup-gcloud@v3`
5. Install Pulumi (`curl -fsSL https://get.pulumi.com | sh`).
6. In `deploy/`:
   ```bash
   pulumi login gs://ac215-triage-pulumi    # state lives in a GCS bucket, not Pulumi Cloud
   pulumi stack select dev
   pulumi up --yes --diff
   ```
7. Print `api_version`, `frontend_version` and `url`, and write them to the run's summary page.

Settings:

- `concurrency: {group: deploy-dev, cancel-in-progress: false}`: one deploy at a time. A second push waits for the first instead of racing it on the same stack.
- `PULUMI_CONFIG_PASSPHRASE` comes from the secret of the same name. It decrypts the stack's secrets (the DB password and the cluster access token) in Pulumi's state.

**How Pulumi logs in to the cluster:** the Kubernetes provider gets a kubeconfig with a **short-lived access token** from the Google provider (`gcp.organizations.get_client_config_output().access_token`). That's `triage-deploy` in CI, or your own `gcloud` login locally. It doesn't use `gke-gcloud-auth-plugin`, because Pulumi starts one plugin process per resource in parallel, and those collided in CI (`exit code 1`). The token lasts about an hour, far longer than a deploy, and is stored encrypted. You still need the plugin for `kubectl` on your laptop.

**Stack config** (`deploy/Pulumi.dev.yaml`, committed):

| Key | Value | Meaning |
|---|---|---|
| `gcp:project` | `ac215-triage` | |
| `gcp:region` | `us-east1` | Cluster region |
| `triage:scaledownSeconds` | `300` | Seconds without requests before the apps go to 0 pods |
| `triage:maxReplicas` | `3` | Upper limit per app |
| `triage:firebaseApiKey` | `AIza…` | The Firebase web app's API key, passed to the frontend's login page. Not a secret: every browser receives it |
| `triage:domain` | *(unset)* | Optional real domain for HTTPS. Unset means `triage-<ip with dashes>.sslip.io` |
| `triage:apiTag` / `triage:frontendTag` | *(unset)* | Optional rollback pin to a commit tag. Unset means `latest` |
| `encryptionsalt` | | Safe to commit. The passphrase itself is never committed |

---

## 7. What Pulumi deploys

`deploy/__main__.py` creates (or updates) everything on every `pulumi up`. It's idempotent: an unchanged resource is left alone.

**GCP resources**

| Resource | Why |
|---|---|
| GKE Autopilot cluster `triage-cluster` (us-east1) | Google manages the nodes. `deletion_protection=False` so `pulumi destroy` works. Gateway API enabled (`CHANNEL_STANDARD`) for the HTTPS entry point |
| Global static IP `triage-gateway-ip` | The public address. Stays the same across deploys |
| Managed SSL certificate `triage-cert` | Google-managed certificate for the domain. Takes about 15–60 min to become `ACTIVE` after the first deploy |
| SSL policy `triage-tls` | TLS 1.2+ only, `MODERN` cipher profile |
| `roles/artifactregistry.reader` on the repo for the Compute Engine default SA | Autopilot nodes pull images as that account. Without it: `ImagePullBackOff` (403) |
| `roles/iam.workloadIdentityUser` on `triage-service-acc` for `default/triage-api` | Workload Identity: API pods act as `triage-service-acc` (Cloud SQL Client, Vertex AI User) with no key file |
| Reads the `DB_PASSWORD` secret | Same secret Cloud Run uses, kept encrypted in Pulumi state |

**Kubernetes resources**

| Resource | Details |
|---|---|
| Helm `keda` 2.21.0 + `keda-add-ons-http` 0.16.0 (namespace `keda`) | Scale to zero on HTTP traffic. Interceptor: 1–3 replicas, `responseHeaderTimeout 600s` (a match takes 60–90 s), `readinessTimeout 300s` (holds requests during a cold start) |
| ServiceAccount `triage-api` | Annotated with `triage-service-acc` (Workload Identity) |
| Secret `db-password`, ConfigMap `triage-api-config` | DB connection (`DB_HOST=127.0.0.1`, the sidecar), `GCP_PROJECT`, `VERTEX_LOCATION=global`, `LLM_MODEL`, `LLM_PROMPT_VERSION=v4` |
| Deployment `triage-api` | No `replicas` field (KEDA owns the count). Cloud SQL Auth Proxy as a native sidecar. Env `APP_VERSION`. Readiness `/health`, liveness `/`. Requests 500m CPU / 1 GiB |
| Deployment `triage-frontend` | Env `API_URL`, `APP_VERSION`, and the Firebase web config (`VITE_FIREBASE_API_KEY`, `_AUTH_DOMAIN`, `_PROJECT_ID`) for the login page. Readiness on TCP 3000 |
| Services `triage-api:8000`, `triage-frontend:3000` | Internal (ClusterIP) |
| HTTPScaledObjects | Host `triage-api` → 0..3 pods, one per 2 requests in flight. Host `triage-frontend` → 0..3, one per 20. `scaledownPeriod 300` |
| Deployment + ConfigMap `triage-edge` (nginx 1.27) | Always on. `/api/…` → interceptor with `Host: triage-api` (prefix stripped), `/` → interceptor with `Host: triage-frontend`. 600 s proxy timeouts. Its own `/healthz` for the load balancer's health checks |
| Service `triage-edge` (ClusterIP) | Internal only. The Gateway is the public entry point |
| Gateway `triage-gateway` (`gke-l7-global-external-managed`) | A Google global load balancer on the static IP. HTTP listener on 80 (only redirects) and HTTPS listener on 443 with the managed certificate |
| HTTPRoutes `triage-route`, `triage-redirect` | HTTPS → `triage-edge:80`. HTTP → 301 to the same address on HTTPS |
| GCPGatewayPolicy | Puts the `triage-tls` SSL policy on the load balancer |
| GCPBackendPolicy | 600 s backend timeout. The default 30 s would cut off a match |
| HealthCheckPolicy | The load balancer checks nginx's `/healthz`, so health checks don't keep the apps awake |

**Request path:** browser → HTTPS Gateway (global load balancer, TLS terminated) → edge nginx → KEDA interceptor → app pod. If the app is at 0 pods, the interceptor holds the request while one starts: about 30 s, or up to about 3 min if Autopilot adds a node.

**Domain:** with no `triage:domain` set, the URL is `https://triage-<ip with dashes>.sslip.io`. sslip.io resolves that name to the IP, so no DNS setup is needed, and a certificate needs a name rather than a bare IP. The domain must also be listed in Firebase → Authentication → Settings → **Authorized domains**, or sign-in fails on the deployed site.

**Stack outputs:** `url` (`https://<domain>`), `domain`, `gateway_ip`, `api_version`, `frontend_version`, `api_image`, `frontend_image`, `cluster`, `kubectl_login`.

**What a deploy changes:** usually only the two Deployments' image and version label (and `APP_VERSION`). Kubernetes does a rolling update. If an app is at 0 pods, only the template changes, and the next request starts a pod with the new image.

---

## 8. Credentials: service accounts and secrets

### Service accounts

| Account | Used by | Roles |
|---|---|---|
| `github-ci@ac215-triage.iam.gserviceaccount.com` | `ci.yml` (`GCP_CI_KEY`) | Artifact Registry Writer (push). For acceptance: Cloud SQL Client and Vertex AI User (project), Secret Manager Secret Accessor on `DB_PASSWORD`. It **can't deploy** |
| `triage-deploy@ac215-triage.iam.gserviceaccount.com` | `deploy.yml` (`GCP_DEPLOY_KEY`) | Kubernetes Engine Admin, Compute Load Balancer Admin (static IP, certificate, SSL policy) and Browser (project). Service Account User on the Compute Engine default SA. Service Account Admin on `triage-service-acc` (to grant Workload Identity). Artifact Registry Administrator on `triage-artifact-repo` (to grant the nodes read access). Secret Manager Secret Accessor + Viewer on `DB_PASSWORD`. Storage Object Admin on `gs://ac215-triage-pulumi` (Pulumi state) |
| `triage-service-acc@ac215-triage.iam.gserviceaccount.com` | The running API (Cloud Run, and GKE via Workload Identity) | Cloud SQL Client, Vertex AI User, Secret Manager Secret Accessor. **No key** is used for it in CI |
| `880378529131-compute@developer.gserviceaccount.com` | GKE Autopilot nodes (image pulls) | Artifact Registry Reader on the repo (granted by Pulumi) |

The acceptance roles are already granted to `github-ci`. To grant them again (e.g. for a new CI account):

```bash
SA=serviceAccount:github-ci@ac215-triage.iam.gserviceaccount.com
gcloud projects add-iam-policy-binding ac215-triage --member=$SA --role=roles/cloudsql.client --condition=None
gcloud projects add-iam-policy-binding ac215-triage --member=$SA --role=roles/aiplatform.user --condition=None
gcloud secrets add-iam-policy-binding DB_PASSWORD --project=ac215-triage --member=$SA --role=roles/secretmanager.secretAccessor
```

### GitHub secrets

Settings → Secrets and variables → Actions (repo owner only):

| Secret | Contents | Used by |
|---|---|---|
| `GCP_CI_KEY` | JSON key of `github-ci` | `ci.yml`: smoke `/health`, acceptance, push |
| `GCP_DEPLOY_KEY` | JSON key of `triage-deploy` | `deploy.yml` |
| `PULUMI_CONFIG_PASSPHRASE` | The `dev` stack's passphrase | `deploy.yml` |

### Rules

- **Never commit a key or the passphrase**, and never put the key JSON in `.env` or anywhere in the repo. Keep key files outside the repo, share them privately, and delete your local copy once the secret is added.
- `DB_PASSWORD` is never a GitHub secret. Both workflows read it from Secret Manager at run time.
- GitHub masks secret values in logs. The acceptance job also masks the DB password it reads (`::add-mask::`).
- To rotate a key: create a new key for the service account, update the GitHub secret, then delete the old key in IAM → Service accounts → Keys.

---

## 9. Everyday procedures

### Ship a change

```bash
# 1. work on a feature branch; CI runs on every push
git switch ashas-branch
git add <files> && git commit -m "..." && git push

# 2. open a PR into main on GitHub, wait for CI to be green, merge

# 3. main -> integrate: tests + acceptance + images pushed as <sha> and latest
git switch integrate && git pull && git merge origin/main && git push
#    ... wait for the CI run on integrate to finish. lint, build and smoke must be green
#    (acceptance may be yellow/red; read its summary, it doesn't block) ...

# 4. integrate -> deploy: pulumi rolls out the new latest images
git switch deploy && git pull && git merge origin/integrate && git push
```

Use `git switch deploy`, not `git checkout deploy`. There's also a `deploy/` folder, so `checkout` is ambiguous.

Then check the Deploy run's summary for the versions and URL, and:

```bash
curl -s https://<domain>/api/health    # "version" should be the new sha
```

**Merge to `deploy` only after the `integrate` run's `push` jobs finish.** Until then `latest` still points to the previous build, and that's what gets deployed.

### Roll back

`latest` always means the newest build, so a rollback pins an older commit tag:

```bash
cd deploy
pulumi config set apiTag 907d5d2         # and/or frontendTag
pulumi up                                # locally, as yourself
```

- `pulumi config set` writes the pin to `deploy/Pulumi.dev.yaml`. For CD to keep it, commit that file and get it onto `deploy`. Otherwise the next Deploy run (which uses the branch's copy, without the pin) goes back to `latest`.
- Undo with `pulumi config rm apiTag`, then `pulumi up` (or commit and push to `deploy`).
- The usual fix-forward alternative: revert the bad commit on `main` and go through integrate → deploy again.

### Redeploy without a new commit

Actions → **Deploy** → Run workflow → branch `deploy`. Use this after `pulumi destroy`, after a failed run you've fixed outside the repo (e.g. a missing role), or after committing a rollback pin.

### Change the acceptance patient

Edit `PATIENT:` in the `acceptance` job's `env` in `ci.yml`. Pick a patient that has been right in recent full eval runs (`src/patients/eval_runs/`). Otherwise the job will be red for reasons that have nothing to do with your change.

### Take everything down (stop paying)

```bash
cd deploy && pulumi destroy                     # cluster, KEDA, load balancer
gcloud sql instances patch trial-matcher-postgres --activation-policy=NEVER --project=ac215-triage
```

Bring it back with `pulumi up` (or the Deploy button) and `--activation-policy=ALWAYS`. A destroy also releases the static IP, so afterwards:
- the IP and the sslip.io domain change (`pulumi stack output url`)
- add the new domain to Firebase's authorized domains
- wait 15–60 min for the new certificate before HTTPS works

---

## 10. Running each piece locally

From the repo root unless noted:

```bash
# lint
uvx ruff@0.17.6 check src

# unit tests for one service (same as the build job)
cd src/api && uv run --python 3.12 pytest -q --cov=. --cov-fail-under=85   # same for ingester, patients
# or exactly like CI, inside docker:
docker build --build-context ingester=src/ingester --build-context patients=src/patients \
  --build-arg COV_FAIL_UNDER=0 -t triage-api:ci src/api

# frontend unit + component tests (same as the frontend build job)
cd src/frontend && npm ci && npm test

# smoke + integration + e2e (no cloud)
mkdir -p ../secrets && cp <your key>.json ../secrets/ci-key.json
COMPOSE="docker compose -f docker-compose.yaml -f docker-compose.ci.yml"
$COMPOSE up -d --build --wait api frontend
uvx --from playwright==1.65.2 playwright install chromium
uvx --with pytest-playwright==0.10.0 --with playwright==1.65.2 pytest -v tests/smoke tests/integration tests/e2e
$COMPOSE down -v

# acceptance (real Cloud SQL + Gemini; Cloud SQL must be running)
export DB_PASSWORD=$(gcloud secrets versions access latest --secret=DB_PASSWORD --project=ac215-triage)
export GOOGLE_APPLICATION_CREDENTIALS=/secrets/<your key>.json \
       CLOUD_SQL_CONNECTION_NAME=ac215-triage:us-east1:trial-matcher-postgres GCP_PROJECT=ac215-triage
docker compose -f docker-compose.yaml -f docker-compose.acceptance.yml up -d --build --wait api cloud-postgres
python3 src/patients/eval_matching.py V005 --markdown report.md --fail-on-miss
docker compose -f docker-compose.yaml -f docker-compose.acceptance.yml down -v

# deploy (as yourself, from deploy/)
cd deploy && pulumi login gs://ac215-triage-pulumi && pulumi stack select dev && pulumi up
```

Notes:

- `pgserver` (the throwaway Postgres in the Python unit tests) only ships Python 3.12 wheels, so pass `--python 3.12` if uv picks a newer Python.
- Both CI overlays turn sign-in off for you. Nothing needs to be set in `.env`.
- The acceptance overlay publishes port 8000, the same as the normal dev `triage-api`. Stop your dev API first, or the acceptance API won't start, and the eval will quietly hit your **dev** API instead.
- `eval_matching.py` saves a JSON to `src/patients/eval_runs/` on every run. Delete local test runs you don't want committed.
- Local `kubectl` needs `gke-gcloud-auth-plugin` on your `PATH`. With Homebrew's SDK: `export PATH="/opt/homebrew/share/google-cloud-sdk/bin:$PATH"`.

---

## 11. Where to find results

Everything lives with the GitHub run. Nothing is uploaded or kept between runs. GitHub deletes runs after its retention period (90 days by default).

| Result | Where |
|---|---|
| Lint errors | `lint` job log |
| Unit test failures + coverage table | `build <service>` job, `docker build` step log |
| Smoke / integration / e2e | `smoke + integration + e2e` job log (pytest `-v` output). On failure, the container logs and `/health` body are printed after it |
| Acceptance | The run's **summary page**: a table with patient, expected trial, confirmed match, result, rank and seconds, then the metrics, then a folded step-by-step section. Also the full text in the `match V005` step log. A warning annotation appears on the run if it missed |
| Pushed images | `push <service>` job log (`pushed …:<sha>`), and Artifact Registry |
| Deployed versions + URL | The Deploy run's **summary page**, and `pulumi stack output` |
| Pulumi diff | The Deploy run's `pulumi up` step log (`--diff`) |

---

## 12. Troubleshooting

### CI

| Symptom | Cause | Fix |
|---|---|---|
| `build` fails at `uv sync --locked` | `uv.lock` out of date with `pyproject.toml` | `uv lock` in that service's folder, commit `uv.lock` |
| `build` fails with `Required test coverage of 85% not reached` (or vitest's `Coverage … does not meet global threshold`) | That service's coverage dropped under 85% | Add tests, or (deliberately) lower `min_cov` in `ci.yml` |
| Whole-app tests get `401 sign in required` | `AUTH_DISABLED` was removed from `docker-compose.ci.yml` | Put it back. The tests can't log in |
| Smoke: `dependency failed to start: container … is unhealthy` | `/health` failed: DB or GCP check | Read the printed `/health` body. `gcp: error` usually means a bad or missing `GCP_CI_KEY` |
| E2E timeouts | Frontend didn't render, or the API errored | Container logs are printed on failure |
| `push`: `denied: Permission "artifactregistry.repositories.uploadArtifacts"` | `github-ci` lost Artifact Registry Writer | Re-grant it on the repo |
| `push` didn't run | Not on `integrate`, or an earlier job failed | Check the branch, and that lint, build and smoke are green |
| Acceptance red | See the table in [§3.4](#34-acceptance-non-blocking) | Non-blocking: investigate, then carry on |

### Deploy

| Symptom | Cause | Fix |
|---|---|---|
| `Cloud Resource Manager API has not been used … or it is disabled` | API off in the project | `gcloud services enable cloudresourcemanager.googleapis.com --project=ac215-triage` (done once already) |
| `compute.regions.list` 403 warning | The Google provider probing regions | Harmless, ignore |
| `gke-gcloud-auth-plugin failed with exit code 1` | Old code that used the exec plugin | Fixed: Pulumi uses an access token now. Make sure `deploy/__main__.py` on `deploy` has the token kubeconfig |
| `no Pulumi.yaml project file found` | Ran Pulumi from the repo root | `cd deploy` |
| `passphrase must be set` / `incorrect passphrase` | `PULUMI_CONFIG_PASSPHRASE` secret missing or wrong | Ask whoever created the stack; the repo owner updates the secret |
| `the stack is currently locked` | A previous run was killed mid-update | Make sure no deploy is running, then `pulumi cancel` from `deploy/` |
| API pods not Ready after a deploy; `pulumi up` waits, then times out | Cloud SQL is stopped, so `/health` (readiness) fails | Start Cloud SQL (`--activation-policy=ALWAYS`), re-run Deploy |
| `ImagePullBackOff` (403) | Nodes can't read the registry | Pulumi grants this; re-run `pulumi up`. Manual fix: `roles/artifactregistry.reader` on the repo for `880378529131-compute@…` |
| Deployed the old version | Merged to `deploy` before `integrate`'s `push` finished | Run Deploy again (button) once `push` is done |
| The site times out at an old address | The static IP was released (after a destroy) | `pulumi stack output url` |
| HTTPS fails (`ERR_SSL_…` / connection reset) right after the first deploy | The managed certificate is still `PROVISIONING` | Wait 15–60 min. Check with `gcloud compute ssl-certificates describe triage-cert --global --format="value(managed.status)"` |
| Login page shows `auth/unauthorized-domain` | The domain isn't in Firebase's authorized domains | Firebase console → Authentication → Settings → Authorized domains → add `pulumi stack output domain` |
| `502` from the site for a few minutes after a deploy | The load balancer is still picking up the backend | Wait. Check `kubectl describe gateway triage-gateway` |
| `pulumi up` 403 on `compute.globalAddresses` / `sslCertificates` | `triage-deploy` lacks Compute Load Balancer Admin | Grant it on the project |
| First request takes 30 s – 3 min | Scale to zero: a pod (and maybe a node) is starting | Expected. `kubectl get pods -w` to watch |

---

## 13. Cost

| Item | When it costs |
|---|---|
| GitHub Actions minutes | Every CI and Deploy run (free tier for this repo's usage) |
| Gemini (acceptance) | About 15 calls per `integrate` push or manual CI run |
| Cloud SQL | Whenever it's running (acceptance and the API both need it) |
| GKE Autopilot | The always-on parts (edge, KEDA, interceptor) plus app pods while awake, plus the cluster fee |
| Global load balancer + static IP | While the stack exists (`pulumi destroy` removes both) |
| Artifact Registry storage | Grows by four images per `integrate` push. Delete old `<sha>` tags now and then |

See [Take everything down](#take-everything-down-stop-paying) to stop the ongoing costs.

---

## 14. File map

| File | Role |
|---|---|
| `.github/workflows/ci.yml` | CI: lint, build + unit, smoke/integration/e2e, acceptance, push |
| `.github/workflows/deploy.yml` | CD: `pulumi up` on the `deploy` branch |
| `ruff.toml` | Lint rules |
| `src/<service>/Dockerfile` | Three-stage builds with the unit tests in the `test` stage (`COV_FAIL_UNDER`, `SKIP_TESTS`) |
| `src/<service>/tests/` | Unit tests (frontend: `src/frontend/src/tests/`, vitest) |
| `src/api/auth.py` | Firebase sign-in check, and the `AUTH_DISABLED` switch the CI overlays use |
| `docker-compose.yaml` | The app for local development (real Cloud SQL via proxy, real Gemini) |
| `docker-compose.ci.yml` | CI overlay: throwaway pgvector database + seeds, fake Gemini, sign-in off |
| `docker-compose.acceptance.yml` | Acceptance overlay: real Cloud SQL + real Gemini, the code in the image, sign-in off |
| `tests/smoke/`, `tests/integration/`, `tests/e2e/` | Whole-app tests (+ `seed.sql`, `fake_gemini.py`) |
| `src/patients/eval_matching.py` | Scores the matching pipeline against `validation_matches.txt` (`--markdown`, `--fail-on-miss` for acceptance) |
| `src/patients/validation_matches.txt` | Answer key: each validation patient's expected trials |
| `deploy/Pulumi.yaml`, `deploy/Pulumi.dev.yaml` | Pulumi project + `dev` stack config |
| `deploy/__main__.py` | The GKE deployment: cluster, IAM, KEDA, apps, edge, HTTPS Gateway, image lookup |
| `deploy/pyproject.toml`, `deploy/uv.lock` | Pulumi program dependencies |
| `src/api/app.py` | `/health`, including `"version"` from `APP_VERSION` |
