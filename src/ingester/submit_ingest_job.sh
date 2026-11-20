#!/bin/bash
# submit_ingest_job.sh - full ingestion as 1 vertex ai job on a t4 gpu, all in the cloud:
#   1. main.py         load trials from the versioned snapshot (in the bucket) into cloud sql
#   2. llm_parse.py    tag new criteria w fine-tuned qwen (n1500 adapter + prompt v4), batched
#   3. embed_criteria  embed new inclusion criteria + trial profiles w gemini-embedding-2
# same pattern as train/submit_job.sh: vertex starts a machine, runs the ingester-train image,
# deletes the machine when it ends -> nothing left running, pay only for runtime (~$0.80/hr).
# the job reaches cloud sql through the cloud sql proxy (in the image), same as cloud-postgres in compose.
# every step skips work that's already done (upserts, already-tagged, already-embedded) -> safe to rerun.
#
# run from the repo root (needs gcloud login + DB_PASSWORD in .env; snapshot copied to the bucket once:
#   gcloud storage cp data/ctgov/* gs://ac215-triage-data/ctgov/ctgov-2026-10-16/ )
#   test run:  bash src/ingester/submit_ingest_job.sh <image tag> 600
#   full run:  bash src/ingester/submit_ingest_job.sh <image tag> all
#   args: <image tag = git commit> <max trials or "all"> [extra llm_parse.py args, e.g. --batch-size 16]
set -e
if [ $# -lt 2 ]; then
    echo "usage: submit_ingest_job.sh <image tag> <max trials or all> [extra llm_parse.py args]"; exit 1
fi
TAG=$1; MAX_TRIALS=$2; shift 2

PROJECT=ac215-triage
REGION=${REGION:-us-east1}  # same region as cloud sql (us-east1) + we have t4 quota there
BUCKET=ac215-triage-data
IMG=us-central1-docker.pkg.dev/$PROJECT/triage-artifact-repo/ingester-train:$TAG
SA=triage-service-acc@$PROJECT.iam.gserviceaccount.com
# versioned snapshot (dataset_v1 in dvc), plain copy in the bucket so the job can read it
SNAPSHOT_DIR=/gcs/$BUCKET/ctgov/ctgov-2026-10-16
# final adapter from ms3 (picked on dev), read through the bucket mount
ADAPTER=/gcs/$BUCKET/train/runs/qwen-lora-n1500-1107-1807/model
NAME=qwen-ingest-$MAX_TRIALS-$(date +%m%d-%H%M)

# db settings from shell, else from .env - never printed or committed
SQL_CONN=${CLOUD_SQL_CONNECTION_NAME:-$(grep '^CLOUD_SQL_CONNECTION_NAME=' .env 2>/dev/null | cut -d= -f2-)}
DB_PASSWORD=${DB_PASSWORD:-$(grep '^DB_PASSWORD=' .env 2>/dev/null | cut -d= -f2-)}
# .env values can be wrapped in quotes (DB_PASSWORD="...") - strip them, or the yaml below breaks
SQL_CONN=${SQL_CONN#\"}; SQL_CONN=${SQL_CONN%\"}
DB_PASSWORD=${DB_PASSWORD#\"}; DB_PASSWORD=${DB_PASSWORD%\"}
if [ -z "$SQL_CONN" ] || [ -z "$DB_PASSWORD" ]; then
    echo "need CLOUD_SQL_CONNECTION_NAME + DB_PASSWORD in shell or .env"; exit 1
fi

# batch 24 by default: 32 was ~2x faster than 16 but hit a gpu out-of-memory warning on the t4
# (15gb) in the 600-trial test, and the longest criteria come last (sorted) -> 24 = safer for a
# long run. extra args come after, so e.g. --batch-size 16 overrides it
TAG_CMD="python llm_parse.py --prompt prompts/prompt_v4.py --adapter $ADAPTER --batch-size 24 $*"
# 1. start the proxy in the background (logs in as the job's service account -> needs cloud sql client role)
# 2. stop if the snapshot isn't there - otherwise main.py would quietly fetch live from ct.gov instead
# 3. load -> tag -> embed. && = each step only runs if the one before worked
ARGS="\"bash\", \"-c\", \"cloud-sql-proxy --port 5432 $SQL_CONN & sleep 5; \
test -f $SNAPSHOT_DIR/manifest.json || { echo no snapshot at $SNAPSHOT_DIR; exit 1; }; \
python main.py && $TAG_CMD && python embed_criteria.py\""

# job config in a temp file (has the db password), deleted on exit
CONFIG=$(mktemp)
trap 'rm -f "$CONFIG"' EXIT
cat > "$CONFIG" <<EOF
workerPoolSpecs:
  - machineSpec:
      machineType: n1-standard-4
      acceleratorType: NVIDIA_TESLA_T4
      acceleratorCount: 1
    replicaCount: 1
    containerSpec:
      imageUri: $IMG
      args: [$ARGS]
      env:
        - {name: DB_HOST, value: "127.0.0.1"}
        - {name: DB_PORT, value: "5432"}
        - {name: DB_USER, value: "postgres"}
        - {name: DB_NAME, value: "trials"}
        - {name: DB_PASSWORD, value: "$DB_PASSWORD"}
        # main.py: which snapshot + how many trials (sorted by nct_id, so 600 = the same first 600 every time)
        - {name: SNAPSHOT_DIR, value: "$SNAPSHOT_DIR"}
        - {name: MAX_TRIALS, value: "$MAX_TRIALS"}
        # embed_criteria.py: gemini on vertex, logged in as the job's service account
        - {name: GCP_PROJECT, value: "$PROJECT"}
        - {name: VERTEX_LOCATION, value: "global"}
        # qwen download cache: ~/.cache isn't writable in the vertex container -> use /tmp
        # (same fix as the pipeline in src/workflow/cli.py)
        - {name: HF_HOME, value: "/tmp/huggingface"}
        # same gpu fix as training: torch finds vertex's gpu driver here
        - {name: LD_LIBRARY_PATH, value: "/usr/local/nvidia/lib64:/usr/local/nvidia/lib"}
serviceAccount: $SA
EOF

echo "submitting $NAME: image $TAG, max trials $MAX_TRIALS, extra args: ${*:-none}, region $REGION"
gcloud ai custom-jobs create --project=$PROJECT --region=$REGION --display-name=$NAME --config="$CONFIG"
echo "check: gcloud ai custom-jobs list --region $REGION --filter=\"displayName=$NAME\""
