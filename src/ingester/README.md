# ingester: data ingestion, criterion tagging, embeddings, model training

One image for several jobs: `ingester` (load trials), `llm-parser` (Qwen tagging) and `embedder` (Gemini embeddings), plus the LoRA training and evaluation code. Setup and running: main [README](../../README.md).

## `ingester`: data ingestion job

- Pipeline scripts:
  - `fetch_trials.py`: pulls studies from the ClinicalTrials.gov v2 API (8 protocol modules), paging through every result
  - `snapshot_trials.py`: saves every open breast cancer trial as a versioned snapshot in `data/ctgov/` (see [Data versioning](../../README.md#data-versioning))
  - `split_criteria.py`: splits eligibility text into individual inclusion/exclusion criteria
  - `classify_criteria.py`: multi-label keyword/regex tagging of criteria (negation, temporal, …)
  - `load_db.py`: applies `schema.sql` and loads a trial into Postgres (`python load_db.py <NCT_ID>`); stores phase, brief summary, conditions and `snapshot_id` per trial
  - `stress_test.py`: runs the splitter over ~200 trials and flags suspicious splits
- `main.py` (the default command) loads trials from the snapshot in `data/ctgov/` (checking its sha256 first), records the snapshot in the `snapshots` table and stamps each trial with its `snapshot_id`. `MAX_TRIALS` sets how many: default 10, `all` for every trial (the snapshot is sorted by NCT ID, so a limit loads the same trials every run). With no snapshot, it falls back to fetching live from CT.gov (`snapshot_id` null). Each run also applies `schema.sql`, which adds new columns and tables (e.g. `trials.phase`, `snapshots`, `llm_criteria`) to an existing database.
- Mounts: `../secrets → /secrets`, `./src/ingester → /app`, `./docker-volumes/data → /data` (not used by the current code), `./data → /versioned-data` (`SNAPSHOT_DIR=/versioned-data/ctgov`).
- Dependencies: `requests`, `psycopg[binary]`, `google-genai` (Gemini on Vertex AI, for `embedder`). Dev: `pytest`, `pgserver`.

## `llm-parser`: Qwen criterion parsing

- Same code and Dockerfile as `ingester`. It is built as its own image (`triage-llm-parser`) with the build arg `UV_SYNC_ARGS="--group llm"`, which adds `torch` and `transformers`. The plain ingester image stays small.
- Default command: `python llm_parse.py`. It parses every criterion in the DB that has no result for the current model and prompt version, and skips the rest.
- Mounts: `../secrets → /secrets`, `./src/ingester → /app` and `./docker-volumes/hf-cache → /home/app/.cache/huggingface`. The ~3 GB Qwen download happens only on the first run.
- Docker on a Mac has no GPU access, so the model runs on CPU in float32. That is much slower than running it natively with `mps`.
- **Fine-tuned model:** `--prompt <prompt file>` and `--adapter <LoRA adapter dir>` run the fine-tuned Qwen instead (see [Model training](../../README.md#model-training-lora-fine-tuning-on-vertex-ai)). Results are saved under their own `model` (`Qwen/Qwen2.5-1.5B-Instruct+lora_n<N>`) and `prompt_version`, next to the base-Qwen rows. It checks the adapter's `train_config.json` and stops if the prompt doesn't match the one it was trained with. The `llm-parser` image doesn't have `peft`, so run it natively (Apple GPU), with the Cloud SQL proxy open on your machine:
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

## `embedder`: criterion embeddings (RAG step 1)

- Same image as `ingester` (`triage-ingester`). Default command: `python embed_criteria.py`. `python embed_criteria.py <NCT_ID>` embeds one trial only.
- Embeds each **inclusion** criterion's text with `gemini-embedding-2` (768 dimensions; which sections get embedded is `SECTIONS` in `embed_criteria.py`) and saves it to `criterion_embeddings` (`criterion_id`, `model`, `text`, `embedding vector(768)`). An HNSW index on the table supports fast top-k search by cosine distance.
- Skips criteria already embedded with the same text and model, and re-embeds a criterion when its text changes. Like `llm_criteria`, the table has no foreign key, so reloading trials doesn't delete embeddings.
- Criteria are stored in Gemini's retrieval-document format, `title: none | text: <criterion>`. Queries searching them use `task: search result | query: <text>` (the patient query in `src/api/retrieval_api.py` does). `gemini-embedding-2` has no `task_type` setting, so the task goes in the text itself.
- Its table lives in `embeddings_schema.sql`, not `schema.sql`, because it needs the pgvector extension (`create extension vector`). Cloud SQL and the test Postgres (`pgserver`) have it. A plain `postgres:16` container doesn't; use `pgvector/pgvector:pg16`.
- Calls Gemini through **Vertex AI** (now named "Agent Platform" in the GCP console), so usage is billed to the GCP project and covered by GCP credits. It logs in with the same service-account key as the other services, so no API key is needed. Requirements: the **Agent Platform API** (`aiplatform.googleapis.com`) enabled, and the **Agent Platform User** role (`roles/aiplatform.user`) on the service account.
- On Vertex, `gemini-embedding-2` takes one text per request, so it makes one call per criterion and saves every 50. On a rate limit (429), it waits as long as Gemini asks and retries.
- We don't use a Gemini API key (AI Studio): those calls are billed to a separate Gemini prepay balance that GCP credits can't pay for.

## Loading trial data into Cloud SQL (shared database)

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

## Loading trial data in the cloud (one Vertex AI job)

The steps above run on your own machine, and step 3 (Qwen tagging) is slow without a GPU. `src/ingester/submit_ingest_job.sh` runs the whole data pipeline as **one Vertex AI custom job** instead, on `n1-standard-4` + 1 × NVIDIA T4, using the `ingester-train` image (the same image as [training](../../src/ingester/README.md#model-training-run-it-on-vertex-ai)):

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

## Model training: data

| | Rows | Source | Where |
|---|---|---|---|
| Training set `train_v1` | 1,500 criteria, 1 per trial | random from the `dataset_v1` snapshot (seed 3150), **skipping every trial in the eval set**, labeled by `gemini-3.8-flash` with prompt v4 | `data/train/` (DVC), copy in `gs://ac215-triage-data/train/labels_v4.csv` |
| Dev set | 50 criteria | hand-labeled; used to pick the model | `data/eval/criterion_labels.csv` |
| Test set | 100 criteria | hand-labeled, held out; scored once per model, never used to make choices | `data/eval/criterion_labels_batch2.csv` |

Smaller runs use the first N rows, so the 500 set is inside the 1,000 set, which is inside the 1,500 set.

## Model training: settings (`train/task.py`)

- **LoRA** (`peft`): Qwen's 1.5B weights stay frozen; small extra matrices on the attention + MLP layers are trained instead (r 16, alpha 32, dropout 0.05, 18.5M trainable parameters = 1.2%). The output is just those matrices, the ~74 MB "adapter", loaded on top of base Qwen to predict.
- **Input / target:** the same input as the app (system prompt v4 + `criterion: <text>`); the target is Gemini's JSON. The loss is computed only on the answer tokens, so it learns to answer rather than copy the prompt.
- **Settings:** 2 epochs, learning rate 2e-4 (5% warmup, then linear decay), batch 1 with 8 gradient-accumulation steps, seed 3150. On the GPU, the frozen base weights are float16 (the T4 has 15 GB) and the LoRA weights float32.
- **Saves** the adapter + `train_config.json` (prompt version, n_train, settings, minutes, peak GPU memory) to `AIP_MODEL_DIR`, i.e. `gs://ac215-triage-data/train/runs/<run>/model/`. `predict_qwen.py` and `llm_parse.py` read `train_config.json` to check they use the prompt the adapter was trained with.
- **W&B:** each run logs loss, learning rate and epoch per step, plus its config, to project `ac215-triage` (entity `sarumu2421-harvard-university`). Needs `WANDB_API_KEY` in the repo's `.env`.

## Model training: run it on Vertex AI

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

## Model training: evaluate an adapter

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
