# ac215_Triage

Finding a clinical trial for a patient means reading the eligibility criteria of hundreds of trials by hand. **Triage** helps a clinical research coordinator do this in minutes. The coordinator enters a patient, and Triage returns the best-fitting open breast cancer trials. For each trial it gives a verdict and a reason for **every** criterion, and it lists the questions the patient's record can't answer yet. Under the hood, a fine-tuned Qwen2.5-1.5B tags each trial criterion, Gemini embeds the criteria for search (RAG) and judges the candidate trials, and everything is stored in Cloud SQL (Postgres + pgvector).

- **App:** [triage-8-233-100-184.sslip.io](https://triage-8-233-100-184.sslip.io/). Sign in with Google or email + password, or create an account. After a quiet period, the first load takes ~30 s while the pods start.
- **Demo video (6 min):** [watch on Google Drive](https://drive.google.com/file/d/1KGgGYo3wLAuPY_P2DHdujE57MySviHw-/view?usp=sharing). The MP4 is also in the repo: [`docs/ms5/video/TriageVideo.mp4`](docs/ms5/video/TriageVideo.mp4).
- **Application design document:** [`docs/ms4/Triage Application Design Document (MS4).pdf`](<docs/ms4/Triage Application Design Document (MS4).pdf>), with diagrams in [`docs/ms4/diagrams/`](docs/ms4/diagrams/).

All services run in Docker, orchestrated with `docker compose`. The deployed app runs on Kubernetes (GKE Autopilot): see [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).

**Milestone 5 (final):** [each deliverable and where to find it](#milestone-5). Earlier milestones: [Milestone 4](#milestone-4), [Milestone 3](#milestone-3-evidence).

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
│   ├── eval.dvc            #   -> data/eval/: hand-labeled criterion eval set
│   └── train.dvc           #   -> data/train/: Gemini-labeled training set for fine-tuning Qwen
├── deploy/                 # Pulumi project: GKE cluster + KEDA scale-to-zero (see Deploying to Kubernetes)
├── docs/                   # ci-cd.md (CI/CD reference), evidence/ (screenshots per milestone objective)
│   ├── ms4/                #   application design document (PDF) + diagrams/ (architecture, data flow, sequence, CI/CD)
│   └── ms5/                #   diagrams/architecture-simple.png (overview) + video/ (demo video MP4 + thumbnail)
├── tests/                  # whole-app tests: smoke/, integration/ (fake Gemini), e2e/ (Playwright)
└── src/
    ├── api/                # FastAPI service (port 8000)
    ├── ingester/           # one-off job: fetch trials -> parse -> load into DB; + train/ (LoRA fine-tuning on Vertex), eval/ (scoring)
    ├── patients/           # one-off job: load the synthetic patients into the DB
    ├── data-versioning/    # DVC container: version + fetch the datasets in data/
    ├── workflow/           # submits the Vertex AI Pipelines (retrain: train -> predict -> score -> gate; eval: predict -> score); see ML workflow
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

## Milestone 5

### Demo video

[![Triage demo video (click to watch)](docs/ms5/video/video_thumbnail.png)](https://drive.google.com/file/d/1KGgGYo3wLAuPY_P2DHdujE57MySviHw-/view?usp=sharing)

6-minute walkthrough: problem, architecture, live demo, challenges. [Watch on Google Drive](https://drive.google.com/file/d/1KGgGYo3wLAuPY_P2DHdujE57MySviHw-/view?usp=sharing) · MP4 in the repo: [`docs/ms5/video/TriageVideo.mp4`](docs/ms5/video/TriageVideo.mp4)

### How Triage works

![How Triage works: ingest (split, tag, embed, store) and match (retrieve, judge, double-check, result)](docs/ms5/diagrams/architecture-simple.png)

The simplified overview from the video. Full diagrams (architecture, data flow, sequence, CI/CD): [`docs/ms4/diagrams/`](docs/ms4/diagrams/).

### Deliverables and evidence

| MS5 requirement | How we meet it | Details and evidence |
|---|---|---|
| **1. Kubernetes deployment** | The app (API, frontend, edge proxy) runs on **GKE Autopilot**, deployed by Pulumi (`deploy/`). | [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi) |
| **1. Manual scaling** | We scaled replicas up and down with `kubectl patch httpscaledobject ... min: 3` / `min: 0`, and load up and down with a `curl` burst. KEDA adds pods (up to 3) under load and removes them ~5 min after the load stops. | Commands: [scaling demo](#kubernetes-deployment-and-scaling-demo) below and [`docs/scaling-demo.md`](docs/scaling-demo.md). Recording: [video on Google Drive](https://drive.google.com/file/d/1mX7rmBoxp4mO3Gtsg5cRnMtTM0TZ3bSy/view?usp=sharing) |
| **2. Unit tests in every container** | Each image (`api`, `ingester`, `patients`, `frontend`) runs its unit tests inside `docker build`, so a failing test fails the build. | [Tests](#tests), [docs/ci-cd.md](docs/ci-cd.md) |
| **2. Integration tests on every PR** | `ci.yml` runs on every pull request. It starts the whole app in Docker Compose, then runs smoke, integration (API → pgvector → fake Gemini) and browser e2e tests. | `pr_checks.png` in [`docs/evidence/ms5/2_ci/`](docs/evidence/ms5/2_ci/) |
| **2. Deploy on merge** | Merging `main` → `integrate` builds the images, tests them and pushes them. Merging `integrate` → `deploy` runs `deploy.yml` (`pulumi up`), which rolls them out on GKE. We added the two extra branches so nothing reaches the cluster until CI on the pushed images is green. | [Continuous deployment](#continuous-deployment) |
| **2. Coverage ≥ 70%** | Line coverage is api 92%, ingester 89%, patients 92% and frontend 99%. The build fails under 85%. | `coverage_*.png` in [`docs/evidence/ms5/2_ci/`](docs/evidence/ms5/2_ci/). What lacks tests: [`untested_modules.md`](docs/evidence/ms5/2_ci/untested_modules.md) |
| **3. Preprocessing, training and evaluation in one pipeline** | A Vertex AI pipeline runs **Train → Predict → Score → Gate**. Preprocessing: the action pulls the DVC version of the training data and stages it in GCS, then Train formats each criterion into the app's prompt and masks the loss to the answer tokens. | [ML workflow](#ml-workflow-vertex-ai-pipelines) |
| **3. Automated retraining** | `ml-pipeline.yml` starts the pipeline on a push to `main` that changes the training data (`data/train.dvc`) or the training code version (`src/workflow/docker-shell.sh`). | `action_run*.png`, `action_triggered_*.png`, `main_run_*.png` in [`docs/evidence/ms5/1_ml_pipeline/`](docs/evidence/ms5/1_ml_pipeline/README.md) |
| **3. Deploy only good models** | The metric is macro F1 on 100 held-out test criteria. A new model is promoted only if **F1 ≥ 0.90** and **F1 ≥ production F1 − 0.02**. Otherwise the Gate step fails and production is unchanged. | [The gate](#the-gate). `pass_gate_graph_and_log.png` (promoted), `full_blocked_*.png` (0.8959, blocked) |

### What's new

- **My Profile: saved results.** On Candidate Trials, **Save results** keeps the patient's full match result (top 3 with every criterion verdict, #4–10) and the Review Queue answers on the user's profile (it asks to save the patient first if needed; later Review Queue answers update the saved copy automatically). **My Profile** (account menu, top right) lists the user's **saved results** and **saved patients** in collapsible cards; opening a saved result shows Candidate Trials again instantly, without re-running matching. API: `GET` / `POST /matches`, `PUT /matches/{match_id}` (own results only). Details: [`api`](#api-http-api) and [`frontend`](#frontend-web-app).
- **Security fix: production frontend (Dec 11, 2026).** The deployed frontend was running the Vite *dev server*, and a known Vite bug let an attacker run a crypto miner in the frontend pod for about 4 minutes (no secrets were in that pod, and the audit logs show nothing else was touched). Fixes:
  - the image now builds the app (`vite build`) and serves the static files with **nginx** (unprivileged, no Node);
  - Vite is updated to **5.4.21**;
  - a Kubernetes **NetworkPolicy blocks all outgoing traffic** from the frontend pods;
  - the pods run as non-root with all Linux capabilities dropped and no service-account token.

  Local `docker compose up` still uses the dev server (hot reload). Details: [`frontend` Dockerfile](#other-dockerfiles) and [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).
- **Automated retraining with a deploy gate.** A second Vertex AI pipeline, **Train → Predict → Score → Gate**, retrains the LoRA adapter, scores it on the 100 held-out test criteria, and promotes it to `gs://ac215-triage-data/production/` only if test macro F1 ≥ 0.90 **and** ≥ the production model's F1 − 0.02. Otherwise the Gate step fails and production is unchanged. GitHub Actions (`.github/workflows/ml-pipeline.yml`) starts it when the training data or the training code changes on `main`. See [ML workflow](#ml-workflow-vertex-ai-pipelines).

### Kubernetes deployment and scaling demo

The app runs on **GKE Autopilot**, deployed by Pulumi (`deploy/`) on every merge to the `deploy` branch. **KEDA's HTTP add-on** scales the `triage-api` and `triage-frontend` pods on live traffic:
- **From 0 to 3 pods.** The API gets 1 pod per 2 requests in flight; the frontend gets 1 pod per 20.
- **Back to 0 after 5 minutes with no requests.**

To test it by hand:
- **Change the replica count yourself.** Patch the minimum: `kubectl patch httpscaledobject triage-api --type=merge -p '{"spec":{"replicas":{"min":3}}}'` brings up 3 pods, and `"min":0` lets them go again.
- **Increase and decrease the load.** Send a burst of requests, for example `seq 10000 | xargs -P 50 -I{} curl -s -o /dev/null $URL/api/health`, and watch with `kubectl get pods -l app=triage-api -w`. The pods scale up to 3 while the load runs and terminate about 5 minutes after it stops.

- **Video of the scaling:** [Watch on Google Drive](https://drive.google.com/file/d/1mX7rmBoxp4mO3Gtsg5cRnMtTM0TZ3bSy/view?usp=sharing). It shows the load test, the pods starting and running, then the pods terminating back to 0.
- **Full instructions** (setup on a Mac or in Cloud Shell, every command, the evidence to collect, and how to record it): [`docs/scaling-demo.md`](docs/scaling-demo.md).
- **How the deployment works:** [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).

### Known issues and limitations

**ML workflow and criterion tagging**
- **The gate compares against a production F1 measured on a different machine.** Production's 0.9199 was scored on a laptop in MS3; the pipeline scores new adapters on a T4 GPU, and greedy decoding can differ slightly between the two. Full retrains with the same recipe scored 0.8959 and 0.8987 and were blocked. Fix: re-score the production adapter inside the pipeline on every run instead of reading its stored F1. Details: [`docs/evidence/ms5/1_ml_pipeline/`](docs/evidence/ms5/1_ml_pipeline/README.md).
- **The test set is small (100 criteria).** A few different answers move macro F1 by ~0.02, so a single run's score is noisy (MS3's 95% CI for the n1500 adapter was [0.87, 0.96]).

**CI and tests**
- **Coverage only counts files the tests import.** Training and evaluation scripts (`train/task.py`, `eval/predict_qwen.py`, `eval/score_qwen.py`) and the pipeline builder (`workflow/cli.py`) have no unit tests; they are checked end to end by running the pipeline. Full list: [`untested_modules.md`](docs/evidence/ms5/2_ci/untested_modules.md).

**Matching (RAG + Gemini)**
- TODO

**Deployment and scaling (Kubernetes)**
- TODO

**App and frontend**
- TODO

**Data**
- **Only tested on synthetic patients.** All patients are LLM-generated (`data/patients/chatgpt_patients.json`) or built to match known trials (the matching validation set); no real patient records were used. Triage is a screening aid, not medical advice: the final eligibility decision stays with the care team.

---

## Milestone 4

**Live app:** [https://triage-8-233-100-184.sslip.io/](https://triage-8-233-100-184.sslip.io/)

### What's new

- **Full app, end to end.** The React frontend now has a home page, login (Firebase: Google or email + password), saved patients ("My Patients"), and the 3 steps Patient Profile → Candidate Trials → Review Queue, with a loading bar while matching runs and visible error / empty states. Screenshots: `docs/evidence/ms4/3_frontend/`. Details: [`frontend`: web app](#frontend-web-app).
- **API extended for the full app.** Every route except `/` and `/health` checks the user's Firebase login token (`Authorization: Bearer <token>`, `src/api/auth.py`). New `POST /patients` + `PUT /patients/{patient_id}` save a patient; each user only sees their own saved patients plus the synthetic ones. All routes: design doc section 7 and `<base URL>/docs`.
- **CI on every push** (GitHub Actions, `.github/workflows/ci.yml`): ruff lint → each service's docker build runs its unit tests + coverage (the build fails under 85%) → the whole app starts in compose (test Postgres + fake Gemini) for smoke, integration and Playwright e2e tests. On the `integrate` branch it also runs an acceptance test (real Cloud SQL + real Gemini, non-blocking) and pushes the 4 images to Artifact Registry, tagged with the commit. Full reference: [docs/ci-cd.md](docs/ci-cd.md).
- **CD to Kubernetes.** Pushing to `deploy` runs `pulumi up`: GKE Autopilot, KEDA scale-to-zero, an internal NGINX edge, and an HTTPS Gateway (Google-managed certificate, TLS 1.2/1.3 only, `http://` redirects). See [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).
- **Data pipeline in the cloud.** One Vertex AI job loads the trial snapshot, tags every criterion with the fine-tuned Qwen, and embeds them with Gemini (MS3 tagged from a laptop). The full run tagged 40,601 criteria (99.7% valid JSON) and embedded 18,969 inclusion criteria + 2,541 trial profiles. See [Loading trial data in the cloud](#loading-trial-data-in-the-cloud-one-vertex-ai-job).
- **Application design document** with 5 diagrams: `docs/ms4/`.

### Run the app locally (one command)

After the [First-time setup](#first-time-setup) (key in `../secrets/`, `.env` from `.env.example`):

```bash
docker compose up --build      # cloud-postgres (Cloud SQL proxy) + api + frontend
```

- **Frontend:** http://localhost:3000 (sign in, or set `AUTH_DISABLED=1` in `.env` to skip login locally)
- **API:** http://localhost:8000, every route documented at http://localhost:8000/docs
- The data lives in the shared Cloud SQL instance, so it must be on (see [Loading trial data into Cloud SQL](#loading-trial-data-into-cloud-sql-shared-database)). Without it, use the local Postgres option in [Running the jobs against a local Postgres](#running-the-jobs-against-a-local-postgres-no-cloud-sql).

### Deliverables and evidence

| MS4 deliverable | Where |
|---|---|
| 1. Application design document | [`docs/ms4/Triage Application Design Document (MS4).pdf`](<docs/ms4/Triage Application Design Document (MS4).pdf>): UI mockups (MS1) + user flow, solution + technical architecture and why we chose each piece, data flow, sequence diagram, API contract, code organization, CI/CD, security. Diagrams as PNG: `docs/ms4/diagrams/` |
| 2. APIs & frontend | Code: `src/api/`, `src/frontend/`. End-to-end screenshots (login → home → patient profile → matching → candidate trials → review queue): `docs/evidence/ms4/3_frontend/1_login.png` … `6_review_queue.png`; MS1 mockups: `ms1_mockup_*.png`. Containerized w the other services in `docker-compose.yaml`; local URLs above |
| 3. CI setup | `.github/workflows/ci.yml` (+ `deploy.yml`), explained in [docs/ci-cd.md](docs/ci-cd.md). Evidence in `docs/evidence/ms4/2_ci/`: `ci_integrate_run_all_green.png` (every job green on `integrate`), `ci_red_run_push_skipped.png` (a failing job stops the run, nothing is pushed), `ci_ingester_coverage_87.png` (coverage report + 85% gate in the build log), `ci_smoke_integration_e2e_15_passed.png` (whole-app tests; 17 since the home-page tests were added), `artifact_registry_api_a0e2af4_latest.png` (images tagged w the commit + `latest`) |
| 4. Automated tests | Unit tests in each service (`src/*/tests/`), whole-app tests in `tests/`, all run by CI on every push: [Tests](#tests) |
| 5. Test documentation | [Tests](#tests): strategy, tools, results, and how to run every suite by hand |
| Cloud data pipeline | [Loading trial data in the cloud](#loading-trial-data-in-the-cloud-one-vertex-ai-job); evidence in `docs/evidence/ms4/1_cloud_tagging/` |

---

## Milestone 3 evidence

### What's new

- **Fine-tuned criterion tagger.** Qwen2.5-1.5B fine-tuned with LoRA on 1,500 Gemini-labeled criteria, trained as serverless Vertex AI custom jobs (T4 GPU) with W&B tracking. 3 runs (500 / 1,000 / 1,500 examples), compared with bootstrap 95% CIs. Test macro F1 went from 0.39 (prompt only) to 0.92. See [Model training](#model-training-lora-fine-tuning-on-vertex-ai).
- **Eval set v2.** 150 hand-labeled criteria: dev 50 + a new held-out test 100 (`data/eval/`, DVC tag `eval_v2.1`), with shared labeling rules (`src/ingester/eval/LABELING.md`) and 4 prompt versions (`src/ingester/prompts/`).
- **Training data versioned.** `data/train/` (DVC tag `train_v1`): 1,500 criteria from the snapshot, none from an eval trial, labeled by Gemini with prompt v4.
- **Fine-tuned tags in the app.** `llm_parse.py --prompt --adapter` tagged all 8,658 criteria in Cloud SQL with the fine-tuned model (99.7% valid JSON), and the deployed API serves them (`LLM_MODEL` / `LLM_PROMPT_VERSION` on Cloud Run).
- **W&B eval runs for every model.** Base Qwen (prompts v2–v4), Gemini and the three fine-tuned adapters are scored with `score_qwen.py --wandb`, so they can be compared side by side in the W&B project `ac215-triage`.
- **Vertex AI pipeline.** An automated Predict → Score evaluation pipeline (`src/workflow/`), with the ingester image built by Cloud Build (`src/ingester/cloudbuild.yaml`). `predict_qwen.py` and `score_qwen.py` got path flags (`--eval-dir`, `--out-dir`, `--scores`) so they can read and write the bucket. See [ML workflow](#ml-workflow-vertex-ai-pipelines).
- **Cloud Run deployment.** The API and frontend now run on Cloud Run. See [Deploying to Cloud Run](#deploying-to-cloud-run-artifact-registry--cloud-run).
- **Better RAG retrieval.** An age and pregnancy pre-filter built from the fine-tuned Qwen tags (`src/api/rag_filters.py`), a second search over trial profiles (title and summary), a Gemini rerank step, and a larger k (50).
- **Matching validation set.** Synthetic patients built to match known trials (`src/patients/generate_validation_patients.py`), and `src/patients/eval_matching.py` to score each step of the matching pipeline against them. Results are saved in `src/patients/eval_runs/`.

### Evidence & Explanations

Screenshots are in `docs/evidence/ms3/`, one folder per MS3 objective (`1_training/`, `2_deployment/`, `3_ml_pipeline/`, `4_monitoring/`, `5_api/`).

| MS3 objective | Evidence |
|---|---|
| 1. Experiment tracking (W&B) | `1_training/wandb_n1500_charts.png` (loss, learning rate, epoch), `1_training/wandb_n1500_config.png` (every setting + runtime + peak GPU memory), `1_training/wandb_qwen_train_loss.png` (the 3 runs overlaid), `1_training/wandb_dev_f1.png` + `wandb_test_f1.png` (macro F1 of all 7 models' eval runs: base Qwen prompts v2–v4, Gemini, the 3 LoRA adapters), `1_training/wandb_negation_metrics.png` (per-type breakdown on dev, negation as an example: TP / FP / FN, precision, recall, F1) |
| 1. Serverless training on Vertex AI | `1_training/vertex_jobs_us_east1.png` + `vertex_jobs_us_central1.png` (the 3 custom jobs, finished), `1_training/vertex_n1500_logs.png` (Cloud Logging: `gpu: Tesla T4`, training steps), `1_training/gcs_adapter_n1500.png` (the trained adapter in the bucket), `1_training/bootstrap_ci_test.png` (results with 95% CIs) |
| 2. Serverless deployment (Cloud Run) | `2_deployment/cloudrun_revisions.png`: `triage-api` live and public in us-east1, its revisions (latest gets 100% of traffic, deployed with `gcloud`). `2_deployment/cloudrun_revision_config.png`: the deployment config (port 8000, 1 CPU / 1 GiB, env vars incl. `LLM_MODEL=…+lora_n1500` / `LLM_PROMPT_VERSION=v4`, `DB_PASSWORD` from Secret Manager, Cloud SQL connection). Config and redeploy commands: [Deploying to Cloud Run](#deploying-to-cloud-run-artifact-registry--cloud-run) |
| 3. ML Workflows with Vertex AI | `3_ml_pipeline/vertex_pipeline_graph.png`: our automated **evaluation pipeline** on Vertex AI Pipelines, both steps succeeded (2/2, 19 min 54 s, serverless, us-central1, run as `triage-service-acc`). **Predict** runs our Qwen tagger on hand-labeled eval criteria on a T4 GPU; **Score** compares those tags to the hand labels and logs the run to W&B. **To run it:** `cd src/workflow && sh docker-shell.sh`, then `python cli.py --pipeline` (or `--predict` / `--score` for one step). Setup, image build and options: [ML workflow](#ml-workflow-vertex-ai-pipelines) |
| 4. Production Monitoring | `4_monitoring/cloudrun_logs_matching.png`: Cloud Logging for one match request on the deployed API (status, latency, then each matching step with its timing and result). `4_monitoring/cloudrun_metrics.png` + `cloudrun_metrics_containers.png`: Cloud Run metrics (request count by 2xx / 5xx, latency, instances, CPU, memory). What's logged and how to read it: [Cloud Run logs](#cloud-run-logs) |
| 5. Working API | `5_api/curl_deployed_api.png`: `GET /trials/{nct_id}` on the deployed URL returns each criterion with its fine-tuned Qwen tags (`llm_types`). `5_api/frontend_live.png`: the deployed frontend showing a live match result. Endpoints, input/output format, example requests and the API tests (`src/api/tests/`, 67 passing) are in [5. Working API: endpoints and examples](#5-working-api-endpoints-and-examples) below |

### 5. Working API: endpoints and examples

Our API is a FastAPI app (`src/api/`) that we deployed on Cloud Run. It's public at `https://triage-api-2h5jmnpc4q-ue.a.run.app`, but the Cloud SQL instance has to be on for it to work. When we run it locally it's at `http://localhost:8000`. You can also try every route from the browser at `<base URL>/docs`. Everything comes back as JSON.

| Method | Path | What you send | What you get back |
|---|---|---|---|
| GET | `/health` | nothing | whether the database and GCP connection work (200 if both are ok, 503 if not) |
| GET | `/trials` | nothing | all the trials we loaded: `nct_id`, `brief_title`, `overall_status`, `phase`, `n_criteria` |
| GET | `/trials/{nct_id}` | a trial ID | that trial and its `criteria[]`, each with its text and the tags from our fine-tuned Qwen (`llm_types`, `llm_items`) |
| GET | `/patients` | nothing | our synthetic patients |
| POST | `/patients/criteria` | patient JSON, optional `?k=` | the retrieval step: the top-k inclusion criteria closest to the patient, with a `similarity` score |
| POST | `/patients/match` | patient JSON, optional `?k=` | **our main endpoint:** the best trial for the patient, a `decision`, the reasoning, and a verdict for each criterion |
| GET | `/patients/{id}/criteria`, `/patients/{id}/match` | a stored patient ID like `P005` | the same as the two POSTs, for a patient that's already in our database |

**Input:** the patient JSON has the same fields as our synthetic patients (`data/patients/chatgpt_patients.json`). If a field is missing, we treat it as unknown. Here's a full example: `docs/evidence/ms2/running_pipeline/sample_P005_input.json`.

**Example requests:**

```bash
API_URL=https://triage-api-2h5jmnpc4q-ue.a.run.app
curl $API_URL/health
curl $API_URL/trials/NCT01185132
curl "$API_URL/patients/P005/match"
curl -X POST "$API_URL/patients/match" -H "Content-Type: application/json" \
  -d @docs/evidence/ms2/running_pipeline/sample_P005_input.json
```

**Example output:** this is what `/patients/match` returned for P005, cut down to the important parts (the full response is in `docs/evidence/ms2/running_pipeline/full_retrieval_pipeline_P005.json`):

```json
{
  "patient_id": "P005",
  "match": {
    "nct_id": "NCT04986579",
    "brief_title": "Scalp Cooling in MBC",
    "decision": "needs_review",
    "clinical_reasoning": "… eligibility cannot be confirmed because key criteria remain unknown. …",
    "patient_explanation": "This clinical trial is studying scalp cooling to help prevent or reduce hair loss …",
    "exclusion_criteria": [
      {"text": "Baseline alopecia (defined CTCAE 5.0 grade > 0, see Appendix B)", "verdict": "unknown",
       "reason": "The patient record does not document whether baseline alopecia … is present."}
    ],
    "tried": ["… the top 3 trials' full results"]
  },
  "trials": ["… ranked candidates, each with its inclusion verdicts"],
  "timings_s": {"retrieve": 1.03, "inclusion_check": 14.66, "confirmation": 29.61, "…": "…"}
}
```
If something goes wrong, you get a 404 for a trial or patient ID that doesn't exist, or a 502 if one of the Gemini steps fails.

**Tests:** we have 67 tests in `src/api/tests/` and they all pass. To run them: `cd src/api && uv run --python 3.12 pytest`. They call the endpoints with FastAPI's `TestClient` and use a temporary local Postgres with pgvector (`pgserver`) that we fill with fake trials, criteria and embeddings, so you don't need Cloud SQL or Gemini to run them.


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
   | `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID` | Login (Firebase). Firebase console → Project settings → Your apps → web app config. Not secret | — (login page says "isn't configured" without them) |
   | `AUTH_DISABLED` | `1` skips login locally: every request counts as `dev-user`. Never set on the deployed app | `0` |

   `DB_HOST` is not in `.env`. Compose sets it to `cloud-postgres` for every service that needs the database.

   The API code also reads `MATCH_MODEL`, `MATCH_THINKING_LEVEL`, `LLM_MODEL` and `LLM_PROMPT_VERSION`, but `docker-compose.yaml` doesn't pass them to the container, so putting them in `.env` has no effect and the code defaults are used. The `LLM_*` defaults (`Qwen/Qwen2.5-1.5B-Instruct+lora_n1500` / `v4`) are the fine-tuned tags, the same ones matching uses; the deployed API sets the same values explicitly (`LLM_MODEL=Qwen/Qwen2.5-1.5B-Instruct+lora_n1500`, `LLM_PROMPT_VERSION=v4`, set on Cloud Run with `gcloud run services update triage-api --update-env-vars=...`). To override one for a run, stop the running API (`docker compose stop api`) and start it with the variable set: `docker compose run --rm --service-ports -e MATCH_MODEL=<model> api`.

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

### Running the jobs against a local Postgres (no Cloud SQL)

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
#    for the fine-tuned model (what the deployed API serves), run natively instead, see `llm-parser` below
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

### Loading trial data in the cloud (one Vertex AI job)

The steps above run on your own machine, and step 3 (Qwen tagging) is slow without a GPU. `src/ingester/submit_ingest_job.sh` runs the whole data pipeline as **one Vertex AI custom job** instead, on `n1-standard-4` + 1 × NVIDIA T4, using the `ingester-train` image (the same image as [training](#run-it-on-vertex-ai)):

1. **Load + split** (`main.py`): reads the versioned trial snapshot (`dataset_v1`, from the bucket) and saves each trial and each single criterion to Cloud SQL.
2. **Tag** (`llm_parse.py`): the fine-tuned Qwen (LoRA adapter `n1500`, read from the bucket, prompt v4) tags every new criterion, in batches of 24.
3. **Embed** (`embed_criteria.py`): `gemini-embedding-2` embeds every new inclusion criterion and trial profile (768-d) for the RAG search.

Vertex starts the machine, runs the 3 steps (each only if the one before worked), and deletes the machine when the job ends, so nothing is left running. The job reaches Cloud SQL through the Cloud SQL proxy inside the container, logged in as `triage-service-acc`. Every step skips work that is already done, so the job is safe to rerun, e.g. for a new snapshot only the new criteria get tagged and embedded.

```bash
# from ac215_Triage/ (needs gcloud login + CLOUD_SQL_CONNECTION_NAME and DB_PASSWORD in .env)
# 0. once: copy the snapshot to the bucket, and build + push the ingester-train image (see Run it on Vertex AI, step 1)
gcloud storage cp data/ctgov/* gs://ac215-triage-data/ctgov/ctgov-2026-10-16/

# 1. Cloud SQL must be on (see above), then submit: <image tag> <max trials or "all"> [extra llm_parse.py args]
bash src/ingester/submit_ingest_job.sh <image tag> 600     # test run: the first 600 trials (sorted by nct_id)
bash src/ingester/submit_ingest_job.sh <image tag> all     # every trial in the snapshot
bash src/ingester/submit_ingest_job.sh <image tag> all --batch-size 16   # override the batch size

# 2. follow it: Vertex AI -> Training -> Custom jobs (region us-east1), or
gcloud ai custom-jobs list --region us-east1
```

- **Region:** `us-east1` by default, the same region as Cloud SQL, with T4 quota. Set `REGION=...` to change it.
- **Batch size 24:** 32 was about 2× faster than 16 but hit a GPU out-of-memory warning on the T4 (15 GB) in the 600-trial test, and the longest criteria come last, so 24 is the safer default for a long run.
- **Secrets:** the DB password is read from `.env` into a temporary job config that is deleted when the script exits. It is never printed or committed.
- **Snapshot check:** the job stops if the snapshot isn't in the bucket, instead of quietly fetching live trials from ClinicalTrials.gov.
- **Result of the full run** (`qwen-ingest-all`, 14 h 27 min): 40,601 criteria tagged with 99.7% valid JSON (40,479 / 40,601), then 18,969 inclusion criteria + 2,541 trial profiles embedded. Evidence in `docs/evidence/ms4/1_cloud_tagging/`: `vertex_ingestall_job_succeeded.png` (the job list), `vertex_ingestall_tag_start.png` + `vertex_ingestall_tag_done.png` (tagging logs), `vertex_ingestall_embed_done.png` (embedding logs), and the `vertex_ingest600_*` files from the 600-trial test run.

---

## Data versioning

Datasets are versioned with **DVC** and stored in the GCS bucket `gs://ac215-triage-data/dvc_store`, following the course's data-versioning tutorial. Git holds only small pointer files (`data/*.dvc`, each with the dataset's content hash), and a git tag (`dataset_v1`, ...) names each version. The data itself is never committed: `.gitignore` excludes `data/ctgov/`, `data/patients/` and `data/eval/`.

Why it matters here: ClinicalTrials.gov changes daily, so the same search returns different trials over time. The pipeline loads trials from a saved, versioned snapshot instead of calling CT.gov live, so every result can be traced to the exact data it came from.

### What is versioned

| Dataset | Path (DVC pointer in git) | Made by | Contents |
|---|---|---|---|
| Trial snapshot | `data/ctgov/` (`data/ctgov.dvc`) | `src/ingester/snapshot_trials.py` | `trials.jsonl.gz` (every open breast cancer trial, full CT.gov JSON) + `manifest.json` (snapshot ID, CT.gov's data date, query, trial count, sha256) |
| Synthetic patients | `data/patients/` (`data/patients.dvc`) | LLM (prompt in `src/patients/chatgpt_patients_prompt.md`) | `chatgpt_patients.json`, 100 patients |
| Training set | `data/train/` (`data/train.dvc`) | `src/ingester/train/make_train_set.py` (rows) + `train/gemini_label.py` (labels) | `criteria.csv` (1,500 criteria, 1 per trial, seed 3150, no eval trials) + `labels_v4.csv` (Gemini `gemini-3.8-flash` labels with prompt v4). Version `train_v1` |
| Eval set | `data/eval/` (`data/eval.dvc`) | Hand-labeled by the team (test rows drawn by `src/ingester/eval/make_eval_set.py --add`) | `criterion_labels.csv` = dev, 50 criteria; `criterion_labels_batch2.csv` = test, 100 new criteria (1 per trial, no overlap w dev). Each labeled for 5 types, plus each labeler's notes. Version `eval_v2.1` (label fixes to match the v4 rules) |


Current version: **`dataset_v1`** = trial snapshot `ctgov-2026-10-16` (3,264 trials, CT.gov data as of 2026-10-16).

### Which data version each container uses

| Container | Reads | Writes | How the version is recorded |
|---|---|---|---|
| `ingester` | `data/ctgov/` snapshot (mounted at `/versioned-data`) | `trials`, `criteria`, `snapshots` tables | Each `trials` row has `snapshot_id`; the `snapshots` table holds that snapshot's manifest. `snapshot_id` null = loaded live from CT.gov before a snapshot existed |
| `llm-parser` | `criteria` | `llm_criteria` | Each row has `model` + `prompt_version`, and the exact `text` it parsed |
| `embedder` | `criteria` (inclusion only) | `criterion_embeddings` | Each row has `model` (`gemini-embedding-2`) and the exact `text` it embedded |
| `embedder` | `trials` (title, conditions, brief summary) | `trial_embeddings` | One profile per trial with inclusion criteria; re-embedded when the text changes |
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

---

## Services

### `cloud-postgres`: Cloud SQL Auth Proxy

- Image: `gcr.io/cloud-sql-connectors/cloud-sql-proxy:2-alpine`. The `-alpine` variant is used because the healthcheck needs `wget`.
- Connects to the Cloud SQL instance in `$CLOUD_SQL_CONNECTION_NAME` using the key in `../secrets` (mounted read-only).
- Listens on `0.0.0.0`, so other containers reach the database at `cloud-postgres:5432`.
- Healthcheck: the proxy's built-in `/readiness` endpoint on port 9090. Every service that uses the database (`api`, `ingester`, `llm-parser`, `embedder`, `patients`) waits for it to be healthy before starting.

### `api`: HTTP API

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
- Docker on a Mac has no GPU access, so the model runs on CPU in float32. That is much slower than running it natively with `mps`.
- **Fine-tuned model:** `--prompt <prompt file>` and `--adapter <LoRA adapter dir>` run the fine-tuned Qwen instead (see [Model training](#model-training-lora-fine-tuning-on-vertex-ai)). Results are saved under their own `model` (`Qwen/Qwen2.5-1.5B-Instruct+lora_n<N>`) and `prompt_version`, next to the base-Qwen rows. It checks the adapter's `train_config.json` and stops if the prompt doesn't match the one it was trained with. The `llm-parser` image doesn't have `peft`, so run it natively (Apple GPU), with the Cloud SQL proxy open on your machine:
  ```bash
  # from ac215_Triage/: the proxy, reachable on localhost:5432
  docker compose run -d -p 5432:5432 --name triage-db-local cloud-postgres
  # from src/ingester/: the adapter from the bucket, then every criterion without a fine-tuned result (~3.8 s each on an M-series Mac)
  gcloud storage cp "gs://ac215-triage-data/train/runs/qwen-lora-n1500-1107-1807/model/*" train/adapters/qwen-lora-n1500-1107-1807/
  DB_HOST=localhost uv run --env-file ../../.env --group llm --group train python llm_parse.py \
    --prompt prompts/prompt_v4.py --adapter train/adapters/qwen-lora-n1500-1107-1807
  # add a trial ID to do one trial, or --limit 5 to try a few
  docker rm -f triage-db-local
  ```
  On 2026-11-08 this tagged all 8,658 criteria in Cloud SQL (8,630 valid JSON) in about 9 hours.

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

- React 18 + Vite on port **3000** (http://localhost:3000). Locally it runs the Vite dev server (hot reload). CI and GKE run the **production image**: the built app served by nginx (see [Other Dockerfiles](#other-dockerfiles)). Pages follow the mockups from MS1: Patient Profile, Candidate Trials, Review Queue, shown in the header as numbered steps (1 › 2 › 3) that get a ✓ when done.
- **Login** (`Login.jsx`, `AuthGate.jsx`, `firebase.js`): Firebase Authentication with **Continue with Google** or email + password (create account, forgot password). Until someone signs in, only the login page shows. The user icon in the top right shows the email and **Sign out**. Needs the `VITE_FIREBASE_*` values in `.env`; `AUTH_DISABLED=1` skips login locally. In the production image these are read when the container starts (written to `/config.js` as `window.__TRIAGE_CONFIG__`), so one image works everywhere; `firebase.js` uses them first and falls back to Vite's `import.meta.env`. Every API call sends the user's token (`apiFetch` in `src/api.js`).
- **Patient Profile** is a form for the fields breast cancer trials check most often (demographics, stage, ER/PR/HER2, BRCA and tumor mutations, metastatic sites and CNS status, therapy history, labs, exclusion flags). A blank field means unknown and becomes `null` in the patient JSON. The dropdown fills the form from **My patients** (your saved ones) or **Synthetic patients** (the `patients` table, loaded with `docker compose run --rm patients`), via the API's `GET /patients`. **Save patient** saves the form to My patients (needs a Patient ID; **Save changes** when one of yours is loaded). Matching doesn't need saving.
- `src/patient.js` converts between the form and patient JSON in the same shape as the synthetic patients, plus `tumor_genomics` and `flags`. **Find Candidate Trials** sends that JSON to the API's `POST /patients/match` (about 25–90 s) and opens **Candidate Trials**, which shows:
  - a card for each of the top 3 trials from the final check, in ranking order, with its decision (Confirmed / Needs review / Not a match), the coordinator's `clinical_reasoning` and collapsible inclusion and exclusion verdicts. The best match is outlined.
  - a "No matching trial" message when all 3 are rejected.
  - the rest of the top 10 (#4–#10) below, with Gemini's one-line summary, marked "Needs review (exclusions not checked)".
  - The patient-facing `patient_explanation` isn't shown yet.
- **Review Queue** lists the criteria the model marked unknown in the top 3 trials. The coordinator answers them and clicks **Save answers**, and each trial's status (Confirmed / Needs review / Not a match) updates on both pages.
- **Save results + My Profile** (`SaveResults.jsx`, `Profile.jsx`): **Save results** on Candidate Trials saves the result for the matched patient (if it isn't a saved patient yet, a small form asks for a Patient ID and saves it first). After that, each **Save answers** in the Review Queue also updates the saved copy; **Update saved results** appears only if that automatic update failed. **My Profile** (account menu) shows collapsible **Saved results** (best match + the top 3 statuses with the answers applied; **Open results →** reopens it without a new match) and **My Saved Patients** (**Open patient** loads it into Patient Profile).
- No profile; waits for `api` to be healthy, so `docker compose up` starts it.
- **Calling the API:** the browser calls `/api/...` on port 3000, and Vite's dev server forwards it to the API with `/api` stripped (`server.proxy` in `vite.config.js`; target `API_URL`, set to `http://api:8000` by compose, or `http://localhost:8000` outside Docker). Same origin for the browser, so the API needs no CORS setup. `src/api.js` has `fetchMatch(patient)` for `POST /patients/match` (full matching) and `fetchTopCriteria(patient, k)` for `POST /patients/criteria` (retrieval only). `findTrials()` in `App.jsx` calls `fetchMatch`; `fetchTopCriteria` isn't used by the UI.
  - Production image: nginx forwards `/api/...` to `API_URL` the same way, but only if `API_URL` is set (CI sets it). On GKE it isn't set: the `triage-edge` nginx already sends `/api/...` to the API, so the frontend pod never needs to make outgoing connections.
- Mounts (dev only): `./src/frontend → /app` (hot reload).
- Without Docker: see [Local development environments](#frontend).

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

### Testing strategy

We test at two levels: a **suite per component** (unit tests, run inside each service's docker build) and a **suite for the whole app** (all containers running together). Each level catches different problems:

| Level | What it checks | Tool | Where | When it runs |
|---|---|---|---|---|
| **Unit** | single functions and modules: snapshot + fetch, criterion splitting, Qwen tag parsing, embedding and db loading (ingester); each route, retrieval, the RAG filters, each matching step, login checks and per-user data (api); patient loading, validation-patient generation and the matching eval (patients); each page, login and the API client (frontend). Gemini, Firebase and the database are faked or use a throwaway local Postgres (`pgserver`) | pytest + pytest-cov; Vitest + Testing Library | `src/*/tests/`, `src/frontend/src/tests/` | inside every `docker build`, so the image we ship is the one that was tested; the build fails under 85% coverage |
| **Smoke** | the app comes up: API + `/health` (db + gcp), trials and patients come from the db, the frontend serves the page and reaches the API | pytest | `tests/smoke/` | every push, whole app in compose |
| **Integration** | the services working together: a full match for a stored patient through API → pgvector (seeded embeddings + Qwen tags) → a fake Gemini server, the age filter, 404s, and the frontend's `/api` proxy | pytest | `tests/integration/` | every push |
| **System (e2e)** | a user flow in a real browser: load a synthetic patient → Find Candidate Trials → the best match and per-criterion verdicts show up; empty form says what's missing; the home page leads to each step | Playwright | `tests/e2e/` | every push |
| **Acceptance** | matching quality with the real system: validation patient V005 through real Cloud SQL + real Gemini, scored against its known answer | `src/patients/eval_matching.py` | `docker-compose.acceptance.yml` | on `integrate`, non-blocking (real LLM output varies and costs money; the result shows on the run's summary page) |

The whole-app tests use a test Postgres and a fake Gemini on purpose: they're free, fast, and give the same answer every run, so a failing test means our code broke, not that the LLM answered differently. Coverage counts everything except the tests themselves and manual scripts that only print output (`src/api/try_match.py`, `src/ingester/stress_test.py`, `src/ingester/try_qwen.py`); the logic they call is tested in its own module.

### Run the tests

Every service's tests also run inside its `docker build` (CI fails a build under **85%** coverage). To run them locally: the Python ones with uv (the `pgserver` dev dependency provides a throwaway local Postgres, so Cloud SQL is not needed), the frontend with npm:

```bash
cd src/api && uv run pytest
cd src/ingester && uv run pytest
cd src/patients && uv run --python 3.12 pytest
cd src/frontend && npm test          # vitest + coverage (unit + component tests, firebase + api faked)
```

| Suite | Tests | Coverage |
|---|---|---|
| ingester | 87 | 89% |
| api | 94 | 92% |
| patients | 35 | 92% |
| frontend | 88 | 99% |
| smoke + integration + e2e (`tests/`, whole app in compose) | 17 (6 + 6 + 5) | — |
| acceptance (1 validation patient, real Cloud SQL + Gemini) | 1 | — |

Numbers from the CI run on `main` at `a4ce87d` (Dec 1), rechecked Dec 11 after the production-frontend change (frontend 88 tests, 99.07% lines; the whole-app tests now run against the nginx production image). Each build job's log has the full coverage table per file.

- API tests run with login off by default (`src/api/tests/conftest.py`); `test_auth.py` tests login itself, and `as_user("alice")` picks who's calling.
- The whole-app tests (`tests/`) run against `docker-compose.ci.yml` with login off (`AUTH_DISABLED=1`).
- The patients tests use `src/patients/tests/sample_patients.json`, so no `dvc pull` is needed.
- `pgserver` only ships Python 3.12 wheels. If `uv` picks a newer Python (e.g. "pgserver only has wheels with … `cp312`"), add `--python 3.12`.

### Replicate CI locally

The same commands CI runs, from the repo root. Each job, what it checks and how to read failures: [docs/ci-cd.md](docs/ci-cd.md) (§3, §10, §12).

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
- To score every validation patient instead of one, see [Scoring the matcher](src/patients/README.md#scoring-the-matcher-eval_matchingpy).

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

## Model training (LoRA fine-tuning on Vertex AI)

The criterion tagger reads one eligibility criterion and returns which of 5 types it is (negation, temporal, numeric, demographic, administrative) plus the separate checks in it, as JSON (`llm_parse.py`). Prompting Qwen2.5-1.5B alone topped out at ~0.4 macro F1, so we fine-tuned it on criteria labeled by Gemini (the teacher; Qwen is the small student we can run ourselves, with no per-call API cost).

### Data

| | Rows | Source | Where |
|---|---|---|---|
| Training set `train_v1` | 1,500 criteria, 1 per trial | random from the `dataset_v1` snapshot (seed 3150), **skipping every trial in the eval set**, labeled by `gemini-3.8-flash` with prompt v4 | `data/train/` (DVC), copy in `gs://ac215-triage-data/train/labels_v4.csv` |
| Dev set | 50 criteria | hand-labeled; used to pick the model | `data/eval/criterion_labels.csv` |
| Test set | 100 criteria | hand-labeled, held out; scored once per model, never used to make choices | `data/eval/criterion_labels_batch2.csv` |

Smaller runs use the first N rows, so the 500 set is inside the 1,000 set, which is inside the 1,500 set.

### Training (`src/ingester/train/task.py`)

- **LoRA** (`peft`): Qwen's 1.5B weights stay frozen; small extra matrices on the attention + MLP layers are trained instead (r 16, alpha 32, dropout 0.05, 18.5M trainable parameters = 1.2%). The output is just those matrices, the ~74 MB "adapter", loaded on top of base Qwen to predict.
- **Input / target:** the same input as the app (system prompt v4 + `criterion: <text>`); the target is Gemini's JSON. The loss is computed only on the answer tokens, so it learns to answer rather than copy the prompt.
- **Settings:** 2 epochs, learning rate 2e-4 (5% warmup, then linear decay), batch 1 with 8 gradient-accumulation steps, seed 3150. On the GPU, the frozen base weights are float16 (the T4 has 15 GB) and the LoRA weights float32.
- **Saves** the adapter + `train_config.json` (prompt version, n_train, settings, minutes, peak GPU memory) to `AIP_MODEL_DIR`, i.e. `gs://ac215-triage-data/train/runs/<run>/model/`. `predict_qwen.py` and `llm_parse.py` read `train_config.json` to check they use the prompt the adapter was trained with.
- **W&B:** each run logs loss, learning rate and epoch per step, plus its config, to project `ac215-triage` (entity `sarumu2421-harvard-university`). Needs `WANDB_API_KEY` in the repo's `.env`.

### Run it on Vertex AI

Each run is a Vertex AI **custom job** on `n1-standard-4` + 1 × NVIDIA T4, running the `ingester-train` image (the ingester code with the `llm` + `train` (+ `eval`) dependency groups). Vertex starts a machine, runs `task.py`, saves the adapter and deletes the machine.

```bash
# 1. build + push the image, tagged with the commit
cd src/ingester
# SKIP_TESTS=1: the tests crash under x86 emulation on a mac - they run in ci on every push instead
docker build --platform linux/amd64 --build-arg SKIP_TESTS=1 --build-arg UV_SYNC_ARGS="--group llm --group train" \
  -t us-central1-docker.pkg.dev/ac215-triage/triage-artifact-repo/ingester-train:$(git rev-parse --short HEAD) .
docker push us-central1-docker.pkg.dev/ac215-triage/triage-artifact-repo/ingester-train:$(git rev-parse --short HEAD)

# 2. submit a run, from ac215_Triage/: <image tag> <n_train> [extra task.py args]
bash src/ingester/train/submit_job.sh e470902 1500
bash src/ingester/train/submit_job.sh e470902 500 --max-steps 10    # quick test (~5 min)
REGION=us-east1 bash src/ingester/train/submit_job.sh e470902 1000  # a 2nd run at the same time

# 3. follow it: Vertex AI -> Training -> Custom jobs (pick the region), or
gcloud ai custom-jobs list --region us-central1
```

- **Permissions:** you need **Service Account User** on `triage-service-acc` (the job runs as it), or the submit fails with "actAs".
- **GPU quota:** 1 T4 in `us-central1` and 1 in `us-east1`, so 2 runs can go at once. A job waits in "Pending" for 5–10 min while Vertex finds a machine.
- **`LD_LIBRARY_PATH`:** `submit_job.sh` sets it to `/usr/local/nvidia/lib64` (where Vertex mounts the GPU driver). Our `python:3.12-slim` image doesn't look there otherwise, so PyTorch can't see the GPU, and `task.py` stops ("no gpu on vertex") instead of training on the CPU. It also sets `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` to avoid running out of GPU memory on long examples.
- **Time / cost:** n500 35 min, n1000 56 min, n1500 82 min (peak GPU memory 9.5 GB); a few dollars in total for the 3 runs.
- **No multi-GPU training:** we didn't need it. Qwen2.5-1.5B with LoRA fits on one T4 (peak 9.5 GB), and the longest run took 82 min.
- Try it locally first (no GPU needed, 2 steps on 8 rows): `uv run --group llm --group train python train/task.py --n-train 8 --max-steps 2 --no-wandb`

### Evaluate

```bash
# from src/ingester: copy an adapter down, predict the 150 eval criteria, score dev + test
gcloud storage cp "gs://ac215-triage-data/train/runs/qwen-lora-n1500-1107-1807/model/*" train/adapters/qwen-lora-n1500-1107-1807/
uv run --group llm --group train python eval/predict_qwen.py --prompt prompts/prompt_v4.py \
  --adapter train/adapters/qwen-lora-n1500-1107-1807          # -> eval/predictions/qwen_v4_lora_n1500.csv
uv run python eval/score_qwen.py eval/predictions/qwen_v4_lora_n1500.csv   # add --wandb to log it

# 95% bootstrap CIs (5,000 resamples of the test set) + paired comparisons, -> eval/bootstrap_ci.csv
uv run python eval/bootstrap_ci.py eval/predictions/qwen_v4.csv eval/predictions/qwen_v4_lora_n500.csv \
  eval/predictions/qwen_v4_lora_n1000.csv eval/predictions/qwen_v4_lora_n1500.csv eval/predictions/gemini_v4.csv
```

### Results

Macro F1 (average of the 5 types' F1); test with a 95% bootstrap CI:

| Model | Dev (50) | Test (100) | Valid JSON (150) |
|---|---|---|---|
| Qwen + prompt v4 (no fine-tuning) | 0.46 | 0.39 [0.29, 0.47] | |
| Qwen + LoRA, 500 examples | 0.81 | 0.89 [0.84, 0.94] | 149 |
| Qwen + LoRA, 1,000 examples | 0.84 | 0.93 [0.88, 0.96] | 148 |
| **Qwen + LoRA, 1,500 examples (final)** | **0.87** | **0.92 [0.87, 0.96]** | 149 |
| Gemini + prompt v4 (teacher) | 0.95 | 0.96 [0.93, 0.99] | |

- **Fine-tuning works:** every adapter beats prompt-only Qwen by ~0.5 F1 (the gap's CI is far above 0 for all 3).
- **More data, diminishing returns:** 1,000 vs 500 is a small but clear gain (+0.03, CI [+0.005, +0.07]); 1,500 vs 1,000 has no clear difference (CI includes 0).
- **Final model = n1500**, picked on **dev** (best dev F1), not test, so the test score stays an honest estimate.
- **Close to the teacher:** about 0.04 below Gemini on test (borderline: CI [+0.003, +0.09]), while running on our own hardware with no per-call cost or rate limits.
- Invalid JSON counts as "tagged nothing". Decoding is deterministic, so rerunning gives the same output.

Outputs: `src/ingester/eval/predictions/`, `eval/scores.csv` (every scoring run), `eval/bootstrap_ci.csv`. The final adapter: `gs://ac215-triage-data/train/runs/qwen-lora-n1500-1107-1807/model/`.

---

## ML workflow (Vertex AI Pipelines)

Two pipelines on Vertex AI Pipelines, both defined in `src/workflow/cli.py`:

- **Retrain (MS5):** Train → Predict → Score → Gate. Retrains the criterion tagger and promotes it only if it is good enough.
- **Eval (MS3):** Predict → Score. Scores an existing model on the eval set.

The steps:

1. **Train:** LoRA fine-tune of Qwen2.5-1.5B on the Gemini-labeled training set (`data/train/`, default 1,500 criteria) on a T4 GPU, about 1.5 h (`src/ingester/train/task.py`, same settings as MS3, logged to W&B). The adapter goes to `<run folder>/model/`.
2. **Predict:** the model (base Qwen, or the new adapter in Retrain) tags the 150 hand-labeled eval criteria on a T4 GPU (`src/ingester/eval/predict_qwen.py`).
3. **Score:** compares the tags with the hand labels (precision, recall and F1 per type, plus macro) and logs the run to W&B (`src/ingester/eval/score_qwen.py --wandb`).
4. **Gate:** decides whether the new adapter replaces the production one (`src/ingester/eval/gate.py`, below).

Each run writes `model/`, `predictions/` and `scores.csv` to its own folder, `gs://ac215-triage-data/pipeline_runs/<run id>/`.

The structure follows the class tutorial ([dlops-io/ml-workflow](https://github.com/dlops-io/ml-workflow)):
- `src/workflow/cli.py` defines the steps (`@dsl.container_component`), chains them with `.after()`, compiles to YAML and submits a `PipelineJob`.
- Every step runs our ingester image (`ingester-train`), built with Cloud Build into Artifact Registry.

### The gate

**Metric:** macro F1 (the average of the 5 tag types) on the 100 held-out test criteria. The new adapter is promoted only if both hold:

1. **F1 ≥ 0.90 (floor).** A broken or undertrained model never gets through. For reference (MS3): base Qwen 0.39, LoRA on 500 examples 0.89, on 1,500 examples 0.92.
2. **F1 ≥ production F1 − 0.02.** It can't be noticeably worse than the model we serve now. The tolerance is 0.02 rather than 0 because with only 100 test criteria scores move by chance (MS3: 1,000 vs 1,500 examples differed by −0.01, 95% CI [−0.05, +0.03]).

- **PASS:** the adapter is copied to `gs://ac215-triage-data/production/model/`, and `production/metrics.json` records its F1, where it came from, and when.
- **BLOCKED:** the Gate step exits with an error, so it shows red, and nothing is copied.

The gate only decides what gets promoted. It never changes the prompt, labels or training settings. Promotion doesn't re-tag the ~40k criteria already in Cloud SQL (that took ~14 h): the next ingestion run uses the promoted adapter. Runs and screenshots: [`docs/evidence/ms5/1_ml_pipeline/`](docs/evidence/ms5/1_ml_pipeline/README.md).

### Automatic trigger (GitHub Actions)

`.github/workflows/ml-pipeline.yml` starts the Retrain pipeline on a push to `main` that changes:

- `data/train.dvc`: new training data. The action pulls that DVC version and copies `labels_v4.csv` to `gs://ac215-triage-data/train/`, where Train reads it.
- `src/workflow/docker-shell.sh`: its `INGESTER_IMAGE` tag is the training code version. New training code means rebuilding the image and bumping the tag.

It can also be started by hand: **Actions → ML pipeline → Run workflow** (set `max_steps` to `2` for a quick, cheap test run). New trial snapshots don't retrain anything; they are tagged by the production model.

The action only submits the run (`--no-wait`) and finishes in under a minute; the run itself (~2 h) shows in Vertex AI. It logs in with the `GCP_CI_KEY` secret (`github-ci` service account) and needs the `WANDB_API_KEY` secret.

### Run it

From your machine, with Docker running:

```bash
cd src/workflow
sh docker-shell.sh            # builds the workflow image + opens a shell in it
                              # (uses your own key: GCP_KEY_FILE=<key>.json sh docker-shell.sh)
python cli.py --retrain       # Train -> Predict -> Score -> Gate (about 2 h)
python cli.py --retrain --max-steps 2   # quick test run (~20 min, the Gate blocks it)
python cli.py --gate          # just the Gate on an existing run folder (--run <folder>, default MS3's n1500)
python cli.py --train         # just Train
python cli.py --pipeline      # Eval: Predict -> Score (about 15-25 min)
python cli.py --predict       # or just one step
python cli.py --score         # just Score, on an existing predictions file (no GPU)
```

Add `--no-wait` to submit and exit without waiting for the run to finish.

Follow the run in **Agent Platform → Pipelines**. Click a step, then **View logs**, to see its output (the Gate prints the new F1, the production F1, the rule and `GATE: PASS` / `GATE: BLOCKED`). The scores also show up as a new run in the W&B project `ac215-triage`, and `gcloud storage cat gs://ac215-triage-data/production/metrics.json` shows the current production model.

To try another prompt or a fine-tuned adapter in the Eval pipeline, change `PREDICT_PROMPT` or `ADAPTER` at the top of `cli.py`.

### Setup and rebuilding

- **GCP (once):**
  - `triage-service-acc` needs Agent Platform User, Storage Admin, Service Account User, Artifact Registry Writer and Logs Writer.
  - Whoever submits needs Cloud Build Editor, Service Account User and Service Usage Consumer.
  - For the GitHub Action, `github-ci` needs Agent Platform User, Storage Object Admin on the bucket, and Service Account User on `triage-service-acc`.
  - Upload the two label files from `data/eval/` to `gs://ac215-triage-data/eval/`. Upload them again whenever the labels change (a new `data/eval.dvc`), because the pipeline scores against this copy.
- **Rebuild the image** after changing anything in `src/ingester/`, since the image holds a copy of the code. After committing (the tests run inside the build):
  ```bash
  gcloud builds submit src/ingester --config src/ingester/cloudbuild.yaml --substitutions _TAG=$(git rev-parse --short HEAD)
  ```
  Then update `INGESTER_IMAGE` in `src/workflow/docker-shell.sh`. On `main` that starts a retrain. Changes to `cli.py` don't need a rebuild.
- The compiled pipelines (`src/workflow/*.yaml`) contain the W&B key, so they are git-ignored.

---

## Deploying to Cloud Run (Artifact Registry + Cloud Run)

The `api` and `frontend` containers run on Cloud Run in `us-east1`, next to the Cloud SQL instance. Their images are stored in Artifact Registry (`triage-artifact-repo`, in `us-central1`). The jobs (`ingester`, `llm-parser`, `embedder`, `patients`) aren't deployed; run them from your machine as described in [Loading trial data into Cloud SQL](#loading-trial-data-into-cloud-sql-shared-database).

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

### Redeploy the API to Cloud Run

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

### Redeploy the frontend to Cloud Run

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

### Change a setting without rebuilding

```bash
# e.g. a different Gemini model for matching
gcloud run services update triage-api --region=$REGION --update-env-vars=MATCH_MODEL=<model>

# new DB password: add a version to the secret, then restart the API so it reads it
grep '^DB_PASSWORD=' .env | cut -d= -f2- | tr -d '"\n' | gcloud secrets versions add DB_PASSWORD --data-file=-
gcloud run services update triage-api --region=$REGION --update-secrets=DB_PASSWORD=DB_PASSWORD:latest
```

### Cloud Run logs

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

### Versions and rollback

```bash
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

## Deploying to Kubernetes (GKE + Pulumi)

The same `api` and `frontend` images also run on **GKE Autopilot**, managed by the **Pulumi** project in `deploy/` (Python). One `pulumi up` creates everything below, and `pulumi destroy` removes it. Both pods **scale to zero** after 5 minutes without requests and start again on the next one.

```
browser ─https─► Gateway (Google load balancer: static IP, managed cert, TLS 1.2+; http → https)
                   └─► triage-edge (nginx, internal, always on)
                         ├─ /api/...  ─► KEDA HTTP interceptor ─► triage-api pods (0..3)  + Cloud SQL proxy sidecar ─► Cloud SQL
                         └─ /...      ─► KEDA HTTP interceptor ─► triage-frontend pods (0..3)
```

What `deploy/__main__.py` creates:

| Resource | What it does |
|---|---|
| GKE Autopilot cluster `triage-cluster` (`us-east1`) | Google manages the nodes; Workload Identity is on by default |
| IAM: Artifact Registry Reader for the nodes' service account | Lets the nodes pull the images (without it: `ImagePullBackOff`, 403) |
| IAM: Workload Identity link | Pods running as the Kubernetes service account `triage-api` act as `triage-service-acc` (Cloud SQL Client, Vertex AI User). No key file |
| Secret `db-password` | Copied from the `DB_PASSWORD` secret in Secret Manager (kept encrypted in Pulumi's state) |
| `triage-api` Deployment + Service | The API image, with the **Cloud SQL Auth Proxy as a sidecar** (GKE has no built-in Cloud SQL connector like Cloud Run). `DB_HOST=127.0.0.1` |
| `triage-frontend` Deployment + Service | The frontend's production image (nginx + built files). Non-root, no privilege escalation, all Linux capabilities dropped, no Kubernetes service-account token |
| NetworkPolicy `triage-frontend-no-egress` | Blocks **all outgoing traffic** from the frontend pods. They only answer requests, so even if one were hacked it couldn't download anything or reach the internet |
| KEDA + KEDA HTTP add-on (Helm charts `keda` 2.21.0, `keda-add-ons-http` 0.16.0) | Scale to zero: the interceptor counts requests per app, holds a request while a pod starts from zero, then forwards it |
| `HTTPScaledObject` per app | 0 to `maxReplicas` pods; a new API pod per 2 requests in flight, a new frontend pod per 20 |
| `triage-edge` (nginx) + internal Service | Sends `/api/...` (prefix stripped) and everything else to the interceptor, with the Host header KEDA routes on. Answers the load balancer's health check at `/healthz` itself, so checks don't wake the app |
| **HTTPS** (Gateway API, like the course's GKE tutorial): `GlobalAddress` `triage-gateway-ip`, `ManagedSslCertificate` `triage-cert`, `SSLPolicy` `triage-tls`, `Gateway` + 2 `HTTPRoute`s, `GCPGatewayPolicy`, `GCPBackendPolicy`, `HealthCheckPolicy` | The public entry point: `https://triage-<ip with dashes>.sslip.io` (sslip.io needs no DNS setup; set `triage:domain` for a real domain). TLS 1.2/1.3 only, `http://` redirects to `https://`, 600 s timeout so long matches aren't cut off |

Images: Pulumi deploys the **newest build** of each one, i.e. whatever `api:latest` / `frontend:latest` points to in Artifact Registry (moved by every `integrate` build, see [Continuous deployment](#continuous-deployment)). It deploys the image by digest, so a new build always rolls out new pods, and puts the build's commit tag on the pods as `APP_VERSION` (and the label `app.kubernetes.io/version`).

Settings are in `deploy/Pulumi.dev.yaml`: `scaledownSeconds` (idle time before scaling to 0, default 300), `maxReplicas` (default 3), `firebaseApiKey` (the login page's Firebase web config, not secret), and optionally `apiTag` / `frontendTag` to pin a commit tag instead of the newest build (for a rollback) and `domain` (a real domain instead of sslip.io).

### One-time setup

```bash
brew install pulumi                                  # the Pulumi CLI
gcloud components install gke-gcloud-auth-plugin    # kubectl logs in to GKE through it (Pulumi uses an access token)
gcloud auth application-default login               # Pulumi's GCP provider uses these credentials

# Pulumi state goes in a GCS bucket (no Pulumi Cloud account needed)
gcloud storage buckets create gs://ac215-triage-pulumi --location=us-east1 --project=ac215-triage
cd deploy
pulumi login gs://ac215-triage-pulumi
export PULUMI_CONFIG_PASSPHRASE='<pick one, share it with the team>'   # encrypts secrets in the state
pulumi stack select dev --create
```

If a `triage-cluster` was already created by hand with `gcloud`, delete it first (`gcloud container clusters delete triage-cluster --region=us-east1`), or Pulumi fails with "already exists".

### Deploy

Cloud SQL must be on, or the API pod never becomes ready and `pulumi up` waits until it times out.

```bash
cd deploy
export PULUMI_CONFIG_PASSPHRASE='<the passphrase>'
pulumi preview          # what would change
pulumi up               # create / update (~10 min the first time: cluster + KEDA)
pulumi stack output url # https://triage-<ip>.sslip.io
```

After the first HTTPS deploy:
- The certificate takes ~15–60 min: `gcloud compute ssl-certificates describe triage-cert --global --format="value(managed.status)"` goes from `PROVISIONING` to `ACTIVE`. Until then `https://` fails.
- Add the domain (`pulumi stack output domain`) to Firebase → Authentication → Settings → **Authorized domains**, or login fails on the deployed site.

Normally you don't run this by hand: a merge into the `deploy` branch runs it in GitHub Actions (see [Continuous deployment](#continuous-deployment)). Running it locally deploys the same thing, the newest images.

```bash
pulumi stack output api_version        # the commit now deployed (also: kubectl get pods -L app.kubernetes.io/version, or curl <url>/api/health)

# roll back: pin the previous commit tag (from the Actions history or `gcloud artifacts docker images list`)
pulumi config set apiTag <sha>         # and/or frontendTag
pulumi up
# back to the newest build
pulumi config rm apiTag && pulumi up
```

A pin is saved in `Pulumi.dev.yaml`: commit it to the `deploy` branch, or the next CD run goes back to the newest build.

### Continuous deployment

Full reference (every job, credentials, procedures, troubleshooting): [docs/ci-cd.md](docs/ci-cd.md).

Three branches, each merge done by hand; GitHub Actions does the rest:

```
feature branch ─PR─► main ─merge─► integrate ─────────────────────────► deploy
                     │             │                                    │
                     ci.yml:       ci.yml: the same tests, then         deploy.yml: pulumi up
                     lint, build,  build all images + push them to      with the newest images
                     unit, smoke,  Artifact Registry as <sha> + latest  (no tests, no builds)
                     integration,
                     e2e tests
```

| You do | GitHub Actions does |
|---|---|
| PR: feature branch → `main` | `ci.yml`: lint, build (+ unit tests), then the whole app in Docker: smoke, integration and browser e2e tests. Nothing is pushed |
| Merge `main` → `integrate` | `ci.yml`: the same tests, then the `push` job builds every image and pushes it as `<commit sha>` and `latest`. Alongside, the non-blocking **acceptance** test (below) |
| **Wait for that run to be green** | |
| Merge `integrate` → `deploy` | `deploy.yml`: `pulumi up`, which looks up `api:latest` / `frontend:latest` and rolls them out on GKE. The run's summary shows the deployed versions and the URL |

```bash
# the two merges, from the command line (or open PRs on GitHub: base integrate <- main, then deploy <- integrate)
git checkout integrate && git pull && git merge origin/main && git push
#   ... wait until the Actions run on integrate passes ...
git checkout deploy && git pull && git merge origin/integrate && git push
```

- **Merge to `deploy` only after the `integrate` run passes.** Until then `latest` still points to the previous build, and that's what gets deployed.
- `ci.yml` doesn't run on the `deploy` branch: those images were already tested on `integrate`.
- **Redeploy without a new commit** (e.g. after the cluster was destroyed and recreated): Actions → Deploy → **Run workflow** on `deploy`.
- **Cloud SQL must be on during a deploy** if an API pod is running: Pulumi waits for the new pod to pass `/health`. If the API is scaled to 0, the deploy only updates the template.
- Only one deploy runs at a time (`concurrency` in `deploy.yml`); a second merge waits for the first.

**Acceptance test (non-blocking).** On `integrate` (and the Run workflow button), the `acceptance` job in `ci.yml` runs the full RAG pipeline for real on one validation patient (`V005`): the API built from this commit, the real Cloud SQL database and real Gemini (`docker-compose.acceptance.yml`), scored by `src/patients/eval_matching.py` the same way as the full eval. The result table (expected vs. confirmed trial, rank, metrics, each step folded) appears on the run's summary page. A wrong match or an error shows as a warning there and never blocks `push` or a deploy. It needs Cloud SQL running; if Cloud SQL is stopped, the job fails, and that doesn't block anything either. Change the patient with `PATIENT:` in the job. To run the same check locally against your running API: `python src/patients/eval_matching.py V005 --markdown report.md --fail-on-miss`.

GitHub secrets it uses (added by the repo owner under Settings → Secrets and variables → Actions):

| Secret | What |
|---|---|
| `GCP_DEPLOY_KEY` | JSON key of the `triage-deploy` service account, used only by `deploy.yml`. Roles: Kubernetes Engine Admin and Browser (project), Service Account User on the Compute Engine default service account, Service Account Admin on `triage-service-acc`, Artifact Registry Administrator on `triage-artifact-repo`, Secret Manager Secret Accessor + Viewer on `DB_PASSWORD`, Storage Object Admin on `gs://ac215-triage-pulumi` |
| `PULUMI_CONFIG_PASSPHRASE` | The `dev` stack's passphrase (decrypts the DB password in Pulumi's state) |
| `GCP_CI_KEY` | (existing) `ci.yml`'s key (`github-ci`): pushes images (Artifact Registry Writer), `/health` in the smoke test, and the acceptance test (Cloud SQL Client + Vertex AI User on the project, Secret Manager Secret Accessor on `DB_PASSWORD`). It can't deploy |

### Scale to zero in practice

Step-by-step scaling demo (manual replica changes, load up and down, evidence and a screen recording): [docs/scaling-demo.md](docs/scaling-demo.md). Recording of the scaling: [video on Google Drive](https://drive.google.com/file/d/1mX7rmBoxp4mO3Gtsg5cRnMtTM0TZ3bSy/view?usp=sharing).

```bash
$(pulumi stack output kubectl_login)   # point kubectl at the cluster
kubectl get pods -w                    # watch pods come and go (one line per status change); Ctrl+C
kubectl get httpscaledobjects          # the scaling rules
```

- After `scaledownSeconds` with no requests, `triage-api` and `triage-frontend` go to **0 pods**. The edge, the interceptor and KEDA keep running.
- The next request is held while a pod starts: about 30 s, or up to ~3 min if Autopilot has to add a node first. The page just loads slowly; it doesn't error.
- The patient list calls the API too, so the first page load after idle wakes both apps.

### Kubernetes logs

Container output goes to **Cloud Logging** automatically, with nothing to set up. CPU and memory go to **Cloud Monitoring**.

```bash
kubectl logs -f deploy/triage-api -c api              # the API: one [1]..[5] line per matching step
kubectl logs -f deploy/triage-api -c cloud-sql-proxy  # database connection
kubectl logs -f deploy/triage-frontend
kubectl logs -n keda -l app.kubernetes.io/component=interceptor   # routing + cold starts
kubectl top pods                                      # CPU / memory per pod

# history, kept after pods scale to 0 (kubectl logs only shows running pods)
gcloud logging read 'resource.type="k8s_container" AND resource.labels.cluster_name="triage-cluster" AND resource.labels.container_name="api" AND textPayload:"V029"' \
  --freshness=1d --order=asc --format='value(timestamp,textPayload)'
```

In the console: **Kubernetes Engine → Workloads → triage-api** (Logs and Observability tabs), **Logging → Logs Explorer** with the filter above, and **Monitoring → Dashboards → GKE**.

### Troubleshooting

- **`ImagePullBackOff`:** the Artifact Registry Reader binding is missing or new (it can take a minute). `kubectl describe pod <pod>` shows the 403.
- **API pod `1/2`:** `/health` is failing. Cloud SQL is off, or the proxy can't log in: `kubectl logs deploy/triage-api -c cloud-sql-proxy` (a `403` means the Workload Identity link is wrong).
- **Page hangs, then 502/504:** the pod didn't become ready within the interceptor's 300 s `readinessTimeout`. Check `kubectl get pods` and the interceptor logs.

### Cost

- **Always on while the cluster exists:** the GKE cluster fee (the free tier covers one Autopilot cluster per billing account), the load balancer, and the small KEDA, interceptor and edge pods.
- **Only while in use:** the API and frontend pods.
- So scaling to zero saves the app pods, not the cluster. When you're done, remove everything with `pulumi destroy`, and stop Cloud SQL.

## Credits

- Favicon (`src/frontend/public/favicon.png`): <a href="https://www.flaticon.com/free-icons/healthcare" title="healthcare icons">Healthcare icons created by Magnific - Flaticon</a>
