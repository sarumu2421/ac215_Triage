# ac215_Triage

Finding a clinical trial for a patient means reading the eligibility criteria of hundreds of trials by hand. **Triage** helps a clinical research coordinator do this in minutes. The coordinator enters a patient, and Triage returns the best-fitting open breast cancer trials. For each trial it gives a verdict and a reason for **every** criterion, and it lists the questions the patient's record can't answer yet. Under the hood, a fine-tuned Qwen2.5-1.5B tags each trial criterion, Gemini embeds the criteria for search (RAG) and judges the candidate trials, and everything is stored in Cloud SQL (Postgres + pgvector).

- **App:** [triage-8-233-100-184.sslip.io](https://triage-8-233-100-184.sslip.io/). Sign in with Google or email + password, or create an account. After a quiet period, the first load takes ~30 s while the pods start.
- **Demo video (6 min):** [watch on Google Drive](https://drive.google.com/file/d/1KGgGYo3wLAuPY_P2DHdujE57MySviHw-/view?usp=sharing). The MP4 is also in the repo: [`docs/ms5/video/TriageVideo.mp4`](docs/ms5/video/TriageVideo.mp4).
- **Application design document:** [`docs/ms4/Triage Application Design Document (MS4).pdf`](<docs/ms4/Triage Application Design Document (MS4).pdf>), with diagrams in [`docs/ms4/diagrams/`](docs/ms4/diagrams/).

All services run in Docker, orchestrated with `docker compose`. The deployed app runs on Kubernetes (GKE Autopilot): see [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).

**Where to find details:**
- **Each container:** [`api`](src/api/README.md) · [`ingester`](src/ingester/README.md) (+ `llm-parser`, `embedder`, model training) · [`patients`](src/patients/README.md) · [`frontend`](src/frontend/README.md) · [`data-versioning`](src/data-versioning/README.md) · [`workflow`](src/workflow/README.md)
- **Deployment:** [Kubernetes](deploy/README.md) · [CI/CD](docs/ci-cd.md) · [scaling demo](docs/scaling-demo.md) · [Cloud Run (MS3)](docs/cloud-run.md)
- **Development and tests:** [Docker setup, local environments, troubleshooting](docs/development.md) · [replicating CI locally](docs/testing.md)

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
| **1. Manual scaling** | We scaled replicas up and down with `kubectl patch httpscaledobject ... min: 3` / `min: 0`, and load up and down with a `curl` burst. KEDA adds pods (up to 3) under load and removes them ~5 min after the load stops. | Commands: [scaling demo](#kubernetes-deployment-and-scaling-demo) below and [`docs/scaling-demo.md`](docs/scaling-demo.md). Recording: [video on Google Drive](https://drive.google.com/file/d/1mX7rmBoxp4mO3Gtsg5cRnMtTM0TZ3bSy/view?usp=sharing). Screenshots: [`docs/ms5/manual_scaling_screenshots/`](docs/ms5/manual_scaling_screenshots/) |
| **2. Unit tests in every container** | Each image (`api`, `ingester`, `patients`, `frontend`) runs its unit tests inside `docker build`, so a failing test fails the build. | [Tests](#tests), [docs/ci-cd.md](docs/ci-cd.md) |
| **2. Integration tests on every PR** | `ci.yml` runs on every pull request. It starts the whole app in Docker Compose, then runs smoke, integration (API → pgvector → fake Gemini) and browser e2e tests. | `pr_checks.png` in [`docs/evidence/ms5/2_ci/`](docs/evidence/ms5/2_ci/) |
| **2. Deploy on merge** | Merging `main` → `integrate` builds the images, tests them and pushes them. Merging `integrate` → `deploy` runs `deploy.yml` (`pulumi up`), which rolls them out on GKE. We added the two extra branches so nothing reaches the cluster until CI on the pushed images is green. | [Continuous deployment](#continuous-deployment) |
| **2. Coverage ≥ 70%** | Line coverage is api 92%, ingester 89%, patients 92% and frontend 99%. The build fails under 85%. | `coverage_*.png` in [`docs/evidence/ms5/2_ci/`](docs/evidence/ms5/2_ci/). What lacks tests: [`untested_modules.md`](docs/evidence/ms5/2_ci/untested_modules.md) |
| **3. Preprocessing, training and evaluation in one pipeline** | A Vertex AI pipeline runs **Train → Predict → Score → Gate**. Preprocessing: the action pulls the DVC version of the training data and stages it in GCS, then Train formats each criterion into the app's prompt and masks the loss to the answer tokens. | [ML workflow](#ml-workflow-vertex-ai-pipelines) |
| **3. Automated retraining** | `ml-pipeline.yml` starts the pipeline on a push to `main` that changes the training data (`data/train.dvc`) or the training code version (`src/workflow/docker-shell.sh`). | `action_run*.png`, `action_triggered_*.png`, `main_run_*.png` in [`docs/evidence/ms5/1_ml_pipeline/`](docs/evidence/ms5/1_ml_pipeline/README.md) |
| **3. Deploy only good models** | The metric is macro F1 on 100 held-out test criteria. A new model is promoted only if **F1 ≥ 0.90** and **F1 ≥ production F1 − 0.02**. Otherwise the Gate step fails and production is unchanged. | [The gate](#the-gate). `pass_gate_graph_and_log.png` (promoted), `full_blocked_*.png` (0.8959, blocked) |

### What's new

- **My Profile: saved results.** On Candidate Trials, **Save results** keeps the patient's full match result (top 3 with every criterion verdict, #4–10) and the Review Queue answers on the user's profile (it asks to save the patient first if needed; later Review Queue answers update the saved copy automatically). **My Profile** (account menu, top right) lists the user's **saved results** and **saved patients** in collapsible cards; opening a saved result shows Candidate Trials again instantly, without re-running matching. API: `GET` / `POST /matches`, `PUT /matches/{match_id}` (own results only). Details: [`api`](src/api/README.md#api-http-api) and [`frontend`](src/frontend/README.md#frontend-web-app).
- **Security fix: production frontend (Dec 11, 2026).** The deployed frontend was running the Vite *dev server*, and a known Vite bug let an attacker run a crypto miner in the frontend pod for about 4 minutes (no secrets were in that pod, and the audit logs show nothing else was touched). Fixes:
  - the image now builds the app (`vite build`) and serves the static files with **nginx** (unprivileged, no Node);
  - Vite is updated to **5.4.21**;
  - a Kubernetes **NetworkPolicy blocks all outgoing traffic** from the frontend pods;
  - the pods run as non-root with all Linux capabilities dropped and no service-account token.

  Local `docker compose up` still uses the dev server (hot reload). Details: [`frontend` Dockerfile](docs/development.md#other-dockerfiles) and [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).
- **Automated retraining with a deploy gate.** A second Vertex AI pipeline, **Train → Predict → Score → Gate**, retrains the LoRA adapter, scores it on the 100 held-out test criteria, and promotes it to `gs://ac215-triage-data/production/` only if test macro F1 ≥ 0.90 **and** ≥ the production model's F1 − 0.02. Otherwise the Gate step fails and production is unchanged. GitHub Actions (`.github/workflows/ml-pipeline.yml`) starts it when the training data or the training code changes on `main`. See [ML workflow](#ml-workflow-vertex-ai-pipelines).

### Kubernetes deployment and scaling demo

The app runs on **GKE Autopilot**, deployed by Pulumi (`deploy/`) on every merge to the `deploy` branch. **KEDA's HTTP add-on** scales the `triage-api` and `triage-frontend` pods on live traffic:
- **From 0 to 3 pods.** The API gets 1 pod per 2 requests in flight; the frontend gets 1 pod per 20.
- **Back to 0 after 5 minutes with no requests.**

To test it by hand:
- **Change the replica count yourself.** Patch the minimum: `kubectl patch httpscaledobject triage-api --type=merge -p '{"spec":{"replicas":{"min":3}}}'` brings up 3 pods, and `"min":0` lets them go again.
- **Increase and decrease the load.** Send a burst of requests, for example `seq 10000 | xargs -P 50 -I{} curl -s -o /dev/null $URL/api/health`, and watch with `kubectl get pods -l app=triage-api -w`. The pods scale up to 3 while the load runs and terminate about 5 minutes after it stops.

- **Video of the scaling:** [Watch on Google Drive](https://drive.google.com/file/d/1mX7rmBoxp4mO3Gtsg5cRnMtTM0TZ3bSy/view?usp=sharing). It shows the load test, the pods starting and running, then the pods terminating back to 0.
- **Screenshots from the video:** [`docs/ms5/manual_scaling_screenshots/`](docs/ms5/manual_scaling_screenshots/): `initial_pods.png` (before the load), `load_command.png` (the load command), `pods_starting.png` (pods scaling up), `pods_running.png` (the pods running), `pods_terminating.png` (pods shutting down about 5 minutes after the load stops).
- **Full instructions** (setup on a Mac or in Cloud Shell, every command, the evidence to collect, and how to record it): [`docs/scaling-demo.md`](docs/scaling-demo.md).
- **How the deployment works:** [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).

### Known issues and limitations

**ML workflow and criterion tagging**
- **The gate compares against a production F1 measured on a different machine.** Production's 0.9199 was scored on a laptop in MS3; the pipeline scores new adapters on a T4 GPU, and greedy decoding can differ slightly between the two. Full retrains with the same recipe scored 0.8959 and 0.8987 and were blocked. Fix: re-score the production adapter inside the pipeline on every run instead of reading its stored F1. Details: [`docs/evidence/ms5/1_ml_pipeline/`](docs/evidence/ms5/1_ml_pipeline/README.md).
- **The test set is small (100 criteria).** A few different answers move macro F1 by ~0.02, so a single run's score is noisy (MS3's 95% CI for the n1500 adapter was [0.87, 0.96]).

**CI and tests**
- **Coverage only counts files the tests import.** Training and evaluation scripts (`train/task.py`, `eval/predict_qwen.py`, `eval/score_qwen.py`) and the pipeline builder (`workflow/cli.py`) have no unit tests; they are checked end to end by running the pipeline. Full list: [`untested_modules.md`](docs/evidence/ms5/2_ci/untested_modules.md).

**Matching (RAG + Gemini)**
- **Slow:** a match takes ~25–90 s, mostly Gemini judging every criterion of 10 trials, plus retries when Vertex is busy (429).
- **Not fully repeatable:** verdicts can differ between runs even at temperature 0. Saved results keep what the coordinator reviewed.
- **Retrieval finds related criteria, not satisfied ones.** For example, a HER2-positive patient can retrieve a "HER2-low" criterion. The Gemini checks catch this, but a trial that is never retrieved is never judged.
- **Breast cancer only:** the snapshot holds only open breast cancer trials, and the patient form only has breast-cancer fields.

**Deployment and scaling (Kubernetes)**
- **Cold starts:** after 5 idle minutes the pods scale to 0, and the next page load takes ~30 s (up to ~3 min if Autopilot has to add a node).
- **Cloud SQL is started and stopped by hand** to save cost. While it's off, `/health` returns 503 and matching fails.
- **Manual `kubectl` changes aren't undone by Pulumi.** It compares against its saved state, not the live cluster, so a deployment scaled by hand stays that way until it's scaled back.
- **The domain is `sslip.io`**, a free hostname based on the IP, instead of a real domain.

**App and frontend**
- **The plain-language `patient_explanation` isn't shown yet**, only the coordinator's clinical reasoning.
- **Saved results are a snapshot.** They aren't re-checked when trials change.

**Data**
- **Only tested on synthetic patients.** All patients are LLM-generated (`data/patients/chatgpt_patients.json`) or built to match known trials (the matching validation set); no real patient records were used. Triage is a screening aid, not medical advice: the final eligibility decision stays with the care team.

---

## Milestone 4

**Live app:** [https://triage-8-233-100-184.sslip.io/](https://triage-8-233-100-184.sslip.io/)

### What's new

- **Full app, end to end.** The React frontend now has a home page, login (Firebase: Google or email + password), saved patients ("My Patients"), and the 3 steps Patient Profile → Candidate Trials → Review Queue, with a loading bar while matching runs and visible error / empty states. Screenshots: `docs/evidence/ms4/3_frontend/`. Details: [`frontend`: web app](src/frontend/README.md#frontend-web-app).
- **API extended for the full app.** Every route except `/` and `/health` checks the user's Firebase login token (`Authorization: Bearer <token>`, `src/api/auth.py`). New `POST /patients` + `PUT /patients/{patient_id}` save a patient; each user only sees their own saved patients plus the synthetic ones. All routes: design doc section 7 and `<base URL>/docs`.
- **CI on every push** (GitHub Actions, `.github/workflows/ci.yml`): ruff lint → each service's docker build runs its unit tests + coverage (the build fails under 85%) → the whole app starts in compose (test Postgres + fake Gemini) for smoke, integration and Playwright e2e tests. On the `integrate` branch it also runs an acceptance test (real Cloud SQL + real Gemini, non-blocking) and pushes the 4 images to Artifact Registry, tagged with the commit. Full reference: [docs/ci-cd.md](docs/ci-cd.md).
- **CD to Kubernetes.** Pushing to `deploy` runs `pulumi up`: GKE Autopilot, KEDA scale-to-zero, an internal NGINX edge, and an HTTPS Gateway (Google-managed certificate, TLS 1.2/1.3 only, `http://` redirects). See [Deploying to Kubernetes](#deploying-to-kubernetes-gke--pulumi).
- **Data pipeline in the cloud.** One Vertex AI job loads the trial snapshot, tags every criterion with the fine-tuned Qwen, and embeds them with Gemini (MS3 tagged from a laptop). The full run tagged 40,601 criteria (99.7% valid JSON) and embedded 18,969 inclusion criteria + 2,541 trial profiles. See [Loading trial data in the cloud](src/ingester/README.md#loading-trial-data-in-the-cloud-one-vertex-ai-job).
- **Application design document** with 5 diagrams: `docs/ms4/`.

### Run the app locally (one command)

After the [First-time setup](#first-time-setup) (key in `../secrets/`, `.env` from `.env.example`):

```bash
docker compose up --build      # cloud-postgres (Cloud SQL proxy) + api + frontend
```

- **Frontend:** http://localhost:3000 (sign in, or set `AUTH_DISABLED=1` in `.env` to skip login locally)
- **API:** http://localhost:8000, every route documented at http://localhost:8000/docs
- The data lives in the shared Cloud SQL instance, so it must be on (see [Loading trial data into Cloud SQL](#loading-trial-data-into-cloud-sql-shared-database)). Without it, use the local Postgres option in [Running the jobs against a local Postgres](docs/development.md#running-the-jobs-against-a-local-postgres-no-cloud-sql).

### Deliverables and evidence

| MS4 deliverable | Where |
|---|---|
| 1. Application design document | [`docs/ms4/Triage Application Design Document (MS4).pdf`](<docs/ms4/Triage Application Design Document (MS4).pdf>): UI mockups (MS1) + user flow, solution + technical architecture and why we chose each piece, data flow, sequence diagram, API contract, code organization, CI/CD, security. Diagrams as PNG: `docs/ms4/diagrams/` |
| 2. APIs & frontend | Code: `src/api/`, `src/frontend/`. End-to-end screenshots (login → home → patient profile → matching → candidate trials → review queue): `docs/evidence/ms4/3_frontend/1_login.png` … `6_review_queue.png`; MS1 mockups: `ms1_mockup_*.png`. Containerized w the other services in `docker-compose.yaml`; local URLs above |
| 3. CI setup | `.github/workflows/ci.yml` (+ `deploy.yml`), explained in [docs/ci-cd.md](docs/ci-cd.md). Evidence in `docs/evidence/ms4/2_ci/`: `ci_integrate_run_all_green.png` (every job green on `integrate`), `ci_red_run_push_skipped.png` (a failing job stops the run, nothing is pushed), `ci_ingester_coverage_87.png` (coverage report + 85% gate in the build log), `ci_smoke_integration_e2e_15_passed.png` (whole-app tests; 17 since the home-page tests were added), `artifact_registry_api_a0e2af4_latest.png` (images tagged w the commit + `latest`) |
| 4. Automated tests | Unit tests in each service (`src/*/tests/`), whole-app tests in `tests/`, all run by CI on every push: [Tests](#tests) |
| 5. Test documentation | [Tests](#tests): strategy, tools, results, and how to run every suite by hand |
| Cloud data pipeline | [Loading trial data in the cloud](src/ingester/README.md#loading-trial-data-in-the-cloud-one-vertex-ai-job); evidence in `docs/evidence/ms4/1_cloud_tagging/` |

---

## Milestone 3 evidence

### What's new

- **Fine-tuned criterion tagger.** Qwen2.5-1.5B fine-tuned with LoRA on 1,500 Gemini-labeled criteria, trained as serverless Vertex AI custom jobs (T4 GPU) with W&B tracking. 3 runs (500 / 1,000 / 1,500 examples), compared with bootstrap 95% CIs. Test macro F1 went from 0.39 (prompt only) to 0.92. See [Model training](#model-training-lora-fine-tuning-on-vertex-ai).
- **Eval set v2.** 150 hand-labeled criteria: dev 50 + a new held-out test 100 (`data/eval/`, DVC tag `eval_v2.1`), with shared labeling rules (`src/ingester/eval/LABELING.md`) and 4 prompt versions (`src/ingester/prompts/`).
- **Training data versioned.** `data/train/` (DVC tag `train_v1`): 1,500 criteria from the snapshot, none from an eval trial, labeled by Gemini with prompt v4.
- **Fine-tuned tags in the app.** `llm_parse.py --prompt --adapter` tagged all 8,658 criteria in Cloud SQL with the fine-tuned model (99.7% valid JSON), and the deployed API serves them (`LLM_MODEL` / `LLM_PROMPT_VERSION` on Cloud Run).
- **W&B eval runs for every model.** Base Qwen (prompts v2–v4), Gemini and the three fine-tuned adapters are scored with `score_qwen.py --wandb`, so they can be compared side by side in the W&B project `ac215-triage`.
- **Vertex AI pipeline.** An automated Predict → Score evaluation pipeline (`src/workflow/`), with the ingester image built by Cloud Build (`src/ingester/cloudbuild.yaml`). `predict_qwen.py` and `score_qwen.py` got path flags (`--eval-dir`, `--out-dir`, `--scores`) so they can read and write the bucket. See [ML workflow](#ml-workflow-vertex-ai-pipelines).
- **Cloud Run deployment.** The API and frontend now run on Cloud Run. See [Deploying to Cloud Run](docs/cloud-run.md#deploying-to-cloud-run-artifact-registry--cloud-run).
- **Better RAG retrieval.** An age and pregnancy pre-filter built from the fine-tuned Qwen tags (`src/api/rag_filters.py`), a second search over trial profiles (title and summary), a Gemini rerank step, and a larger k (50).
- **Matching validation set.** Synthetic patients built to match known trials (`src/patients/generate_validation_patients.py`), and `src/patients/eval_matching.py` to score each step of the matching pipeline against them. Results are saved in `src/patients/eval_runs/`.

### Evidence & Explanations

Screenshots are in `docs/evidence/ms3/`, one folder per MS3 objective (`1_training/`, `2_deployment/`, `3_ml_pipeline/`, `4_monitoring/`, `5_api/`).

| MS3 objective | Evidence |
|---|---|
| 1. Experiment tracking (W&B) | `1_training/wandb_n1500_charts.png` (loss, learning rate, epoch), `1_training/wandb_n1500_config.png` (every setting + runtime + peak GPU memory), `1_training/wandb_qwen_train_loss.png` (the 3 runs overlaid), `1_training/wandb_dev_f1.png` + `wandb_test_f1.png` (macro F1 of all 7 models' eval runs: base Qwen prompts v2–v4, Gemini, the 3 LoRA adapters), `1_training/wandb_negation_metrics.png` (per-type breakdown on dev, negation as an example: TP / FP / FN, precision, recall, F1) |
| 1. Serverless training on Vertex AI | `1_training/vertex_jobs_us_east1.png` + `vertex_jobs_us_central1.png` (the 3 custom jobs, finished), `1_training/vertex_n1500_logs.png` (Cloud Logging: `gpu: Tesla T4`, training steps), `1_training/gcs_adapter_n1500.png` (the trained adapter in the bucket), `1_training/bootstrap_ci_test.png` (results with 95% CIs) |
| 2. Serverless deployment (Cloud Run) | `2_deployment/cloudrun_revisions.png`: `triage-api` live and public in us-east1, its revisions (latest gets 100% of traffic, deployed with `gcloud`). `2_deployment/cloudrun_revision_config.png`: the deployment config (port 8000, 1 CPU / 1 GiB, env vars incl. `LLM_MODEL=…+lora_n1500` / `LLM_PROMPT_VERSION=v4`, `DB_PASSWORD` from Secret Manager, Cloud SQL connection). Config and redeploy commands: [Deploying to Cloud Run](docs/cloud-run.md#deploying-to-cloud-run-artifact-registry--cloud-run) |
| 3. ML Workflows with Vertex AI | `3_ml_pipeline/vertex_pipeline_graph.png`: our automated **evaluation pipeline** on Vertex AI Pipelines, both steps succeeded (2/2, 19 min 54 s, serverless, us-central1, run as `triage-service-acc`). **Predict** runs our Qwen tagger on hand-labeled eval criteria on a T4 GPU; **Score** compares those tags to the hand labels and logs the run to W&B. **To run it:** `cd src/workflow && sh docker-shell.sh`, then `python cli.py --pipeline` (or `--predict` / `--score` for one step). Setup, image build and options: [ML workflow](#ml-workflow-vertex-ai-pipelines) |
| 4. Production Monitoring | `4_monitoring/cloudrun_logs_matching.png`: Cloud Logging for one match request on the deployed API (status, latency, then each matching step with its timing and result). `4_monitoring/cloudrun_metrics.png` + `cloudrun_metrics_containers.png`: Cloud Run metrics (request count by 2xx / 5xx, latency, instances, CPU, memory). What's logged and how to read it: [Cloud Run logs](docs/cloud-run.md#cloud-run-logs) |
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
- Optional, for running Python code and tests outside Docker: [uv](https://docs.astral.sh/uv/) **0.10.9** (the same version pinned in the Dockerfiles). uv downloads Python 3.12 itself if needed (see [Local development environments](docs/development.md#local-development-environments))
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

### Using the app

1. **Sign in** (Google or email + password), then open **Patient Profile**. Fill in the form, or load a synthetic patient or one of **My patients** from the dropdown. Leave a field blank if it's unknown. **Save patient** keeps it for later.
2. **Find Candidate Trials** (~25–90 s). You get the top 3 trials, each with a decision (Confirmed / Needs review / Not a match), the clinical reasoning, and collapsible inclusion and exclusion verdicts. Trials #4–10 are listed below.
3. **Review Queue:** answer the criteria the model marked unknown. Each trial's status updates.
4. **Save results** stores the match and your answers. **My Profile** (top right) lists saved results and saved patients.

Screenshots of each step: [`docs/evidence/ms4/3_frontend/`](docs/evidence/ms4/3_frontend/). API endpoints with example requests and output: [Working API: endpoints and examples](#5-working-api-endpoints-and-examples).

### Other commands

Running one job at a time, shells into containers, auto-reload, logs, and running the jobs against a local Postgres instead of Cloud SQL: [`docs/development.md`](docs/development.md#individual-commands).

### Checking the API

```bash
curl http://localhost:8000/          # {"message": "triage API placeholder"}
curl http://localhost:8000/health    # 200 if DB + GCP checks pass, 503 otherwise
```

### Loading trial data into Cloud SQL (shared database)

Cloud SQL is the team's shared database, and it is **already loaded**. You only need this for a new trial snapshot or after a schema change. Stopping the instance keeps the data; only deleting it destroys data.

```bash
gcloud sql instances patch trial-matcher-postgres --project ac215-triage --activation-policy=ALWAYS   # turn it on
docker compose run --rm data-versioning dvc pull       # the versioned snapshot + patients
docker compose run --rm -e MAX_TRIALS=all ingester     # load + split trials
docker compose run --rm patients                       # load synthetic patients
docker compose run --rm llm-parser                     # Qwen tags (slow on CPU; see the ingester README for the fine-tuned model)
docker compose run --rm --no-deps embedder             # Gemini embeddings
gcloud sql instances patch trial-matcher-postgres --project ac215-triage --activation-policy=NEVER    # turn it off
```

Every job skips work that's already done, so it's safe to rerun. To run all of it on a GPU in the cloud instead, use **one Vertex AI job**: `bash src/ingester/submit_ingest_job.sh <image tag> all`. Step-by-step notes and the cloud job: [`src/ingester/README.md`](src/ingester/README.md#loading-trial-data-into-cloud-sql-shared-database).

---

## Data versioning

Datasets are versioned with **DVC** and stored in the GCS bucket `gs://ac215-triage-data/dvc_store`, following the course's data-versioning tutorial. Git holds only small pointer files (`data/*.dvc`, each with the dataset's content hash), and a git tag (`dataset_v1`, ...) names each version. The data itself is never committed: `.gitignore` excludes `data/ctgov/`, `data/patients/` and `data/eval/`.

Why it matters here: ClinicalTrials.gov changes daily, so the same search returns different trials over time. The pipeline loads trials from a saved, versioned snapshot instead of calling CT.gov live, so every result can be traced to the exact data it came from.

Current version: **`dataset_v1`** = trial snapshot `ctgov-2026-10-16` (3,264 trials). Four datasets are versioned: the trial snapshot (`data/ctgov/`), the synthetic patients (`data/patients/`), the Gemini-labeled training set (`data/train/`) and the hand-labeled eval set (`data/eval/`). Each database row records the snapshot, model and prompt version that produced it.

```bash
docker compose run --rm data-versioning dvc pull     # get the data after cloning or pulling
```

What each dataset holds, which version each container uses, and how to make a new version or go back to one: [`src/data-versioning/README.md`](src/data-versioning/README.md#what-is-versioned).

---

## Services

### `cloud-postgres`: Cloud SQL Auth Proxy

- Image: `gcr.io/cloud-sql-connectors/cloud-sql-proxy:2-alpine`. The `-alpine` variant is used because the healthcheck needs `wget`.
- Connects to the Cloud SQL instance in `$CLOUD_SQL_CONNECTION_NAME` using the key in `../secrets` (mounted read-only).
- Listens on `0.0.0.0`, so other containers reach the database at `cloud-postgres:5432`.
- Healthcheck: the proxy's built-in `/readiness` endpoint on port 9090. Every service that uses the database (`api`, `ingester`, `llm-parser`, `embedder`, `patients`) waits for it to be healthy before starting.

Each container has its own README with the details: scripts or routes, mounts, dependencies and commands.

| Container | What it does | Details |
|---|---|---|
| `api` | FastAPI on port 8000: trials, patients (per user), saved results, RAG retrieval and the 5-step matching pipeline. Every route except `/` and `/health` needs a Firebase login | [`src/api/README.md`](src/api/README.md) |
| `ingester` | Loads trials from the versioned snapshot and splits their criteria. The same image runs `llm-parser` (Qwen tagging) and `embedder` (Gemini embeddings), and holds the training and eval code | [`src/ingester/README.md`](src/ingester/README.md) |
| `patients` | Loads the synthetic patients; builds the validation set and scores the matcher | [`src/patients/README.md`](src/patients/README.md) |
| `data-versioning` | DVC: version, push and pull the datasets in `data/` | [`src/data-versioning/README.md`](src/data-versioning/README.md) |
| `frontend` | React + Vite app: login, Patient Profile → Candidate Trials → Review Queue, My Profile. Dev server locally, nginx in production | [`src/frontend/README.md`](src/frontend/README.md) |
| `workflow` | Submits the Vertex AI pipelines (retrain, eval); see [ML workflow](#ml-workflow-vertex-ai-pipelines) | [`src/workflow/README.md`](src/workflow/README.md) |

---

## Development

Reference for working on the code: [`docs/development.md`](docs/development.md).
- **How the Docker setup is structured:** the shared Python Dockerfile template, the frontend's multi-stage image, entrypoints and compose conventions.
- **Local development environments:** running the Python services and the frontend outside Docker with uv and npm.
- **Dependencies:** adding a package with `uv add` or `npm install`.
- **Troubleshooting:** common errors (`cloud-postgres` unhealthy, `gcloud` permissions, `/health` 503, stale `uv.lock`).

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

The exact commands CI runs (lint, unit tests inside Docker, the whole-app tests, and the acceptance test): [`docs/testing.md`](docs/testing.md).

---

## Model training (LoRA fine-tuning on Vertex AI)

The criterion tagger reads one eligibility criterion and returns which of 5 types it is (negation, temporal, numeric, demographic, administrative) plus the separate checks in it, as JSON (`llm_parse.py`). Prompting Qwen2.5-1.5B alone topped out at ~0.4 macro F1, so we fine-tuned it on criteria labeled by Gemini (the teacher; Qwen is the small student we can run ourselves, with no per-call API cost).

### Data and training settings

The training set is 1,500 criteria (1 per trial, none from an eval trial) labeled by Gemini with prompt v4 (`data/train/`, DVC `train_v1`). The dev set is 50 hand-labeled criteria, used to pick the model; the test set is 100 hand-labeled criteria, held out. Training uses LoRA (r 16, 1.2% of the weights trainable), 2 epochs, and computes the loss only on the answer tokens. Each run is logged to W&B. Full table and settings: [`src/ingester/README.md`](src/ingester/README.md#model-training-data).

### Run it and evaluate

Training runs as a Vertex AI custom job on a T4 GPU (`src/ingester/train/submit_job.sh`), and `eval/predict_qwen.py` + `eval/score_qwen.py` score an adapter on the eval set. Commands, permissions, GPU quota and cost: [`src/ingester/README.md`](src/ingester/README.md#model-training-run-it-on-vertex-ai).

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

One-time GCP roles, uploading the eval labels, and rebuilding the `ingester-train` image after code changes: [`src/workflow/README.md`](src/workflow/README.md#setup-and-rebuilding).

---

## Deploying to Cloud Run (MS3)

In MS3 the `api` and `frontend` ran on **Cloud Run** (`us-east1`), with images in Artifact Registry. The app now runs on Kubernetes (below). The Cloud Run steps (build, push, deploy, settings, logs, rollback, cost) are kept in [`docs/cloud-run.md`](docs/cloud-run.md).

---

## Deploying to Kubernetes (GKE + Pulumi)

The `api` and `frontend` run on **GKE Autopilot**. The Pulumi project in `deploy/` creates the cluster, the deployments, KEDA scale-to-zero and an HTTPS Gateway (Google-managed certificate, TLS 1.2+). Both apps **scale to zero** after 5 idle minutes and start again on the next request.

```
browser ─https─► Gateway (Google load balancer: static IP, managed cert; http → https)
                   └─► triage-edge (nginx, always on)
                         ├─ /api/... ─► KEDA interceptor ─► triage-api pods (0–3) + Cloud SQL proxy sidecar ─► Cloud SQL
                         └─ /...     ─► KEDA interceptor ─► triage-frontend pods (0–3, nginx, no outgoing traffic)
```

**Deploy by hand.** Cloud SQL must be on. The one-time setup (Pulumi CLI, state bucket, passphrase) is in [`deploy/README.md`](deploy/README.md#one-time-setup).

```bash
cd deploy
export PULUMI_CONFIG_PASSPHRASE='<team passphrase>'
pulumi preview               # what would change
pulumi up                    # ~10 min the first time; deploys the newest api:latest / frontend:latest
pulumi stack output url      # https://triage-<ip>.sslip.io
```

To roll back, pin an older image with `pulumi config set apiTag <sha>` and run `pulumi up`.

### Continuous deployment

Normally you don't deploy by hand. Each merge is done by hand, and GitHub Actions does the rest:

| You do | GitHub Actions does |
|---|---|
| Open a PR into `main` | `ci.yml`: lint, build every image (unit tests inside), then smoke, integration and e2e tests on the whole app |
| Merge `main` → `integrate` | the same tests, then push every image as `<sha>` and `latest`, plus a non-blocking acceptance test with real Cloud SQL + Gemini |
| Merge `integrate` → `deploy` (after that run is green) | `deploy.yml`: `pulumi up` rolls the new images out on GKE |

Every resource Pulumi creates, settings, the CD details and secrets, scale to zero, logs, troubleshooting and cost: [`deploy/README.md`](deploy/README.md). Every CI/CD job: [`docs/ci-cd.md`](docs/ci-cd.md). Scaling demo: [`docs/scaling-demo.md`](docs/scaling-demo.md).

---

## Credits

- Favicon (`src/frontend/public/favicon.png`): <a href="https://www.flaticon.com/free-icons/healthcare" title="healthcare icons">Healthcare icons created by Magnific - Flaticon</a>
