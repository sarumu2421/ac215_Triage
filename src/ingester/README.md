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
