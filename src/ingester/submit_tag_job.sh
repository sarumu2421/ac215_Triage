#!/bin/bash
# submit_tag_job.sh - tag criteria in cloud sql w fine-tuned qwen (llm_parse.py, n1500 adapter + prompt v4)
# as a vertex ai job on a t4 gpu. same pattern as train/submit_job.sh: vertex starts a machine, runs the
# ingester-train image, deletes the machine when it ends -> nothing left running, pay only for runtime.
# the job reaches cloud sql through the cloud sql proxy (in the image), same as cloud-postgres in compose.
# llm_parse.py skips criteria already tagged w this model + prompt -> only new criteria get tagged.
#
# run from the repo root (needs gcloud login + DB_PASSWORD in .env):
#   smoke test: bash src/ingester/submit_tag_job.sh <image tag> --limit 20
#   test run:   bash src/ingester/submit_tag_job.sh <image tag>       (all untagged, rn the 987 new ones)
#   args: <image tag = git commit> [extra llm_parse.py args]
set -e
if [ $# -lt 1 ]; then
    echo "usage: submit_tag_job.sh <image tag> [extra llm_parse.py args]"; exit 1
fi
TAG=$1; shift

PROJECT=ac215-triage
REGION=${REGION:-us-east1}  # same region as cloud sql (us-east1) + we have t4 quota there
BUCKET=ac215-triage-data
IMG=us-central1-docker.pkg.dev/$PROJECT/triage-artifact-repo/ingester-train:$TAG
SA=triage-service-acc@$PROJECT.iam.gserviceaccount.com
# final adapter from ms3 (picked on dev), read through the bucket mount
ADAPTER=/gcs/$BUCKET/train/runs/qwen-lora-n1500-1107-1807/model
NAME=qwen-tag-$(date +%m%d-%H%M)
[ $# -gt 0 ] && NAME=$NAME-test  # extra args (e.g. --limit) = not a full run

# db settings from shell, else from .env - never printed or committed
SQL_CONN=${CLOUD_SQL_CONNECTION_NAME:-$(grep '^CLOUD_SQL_CONNECTION_NAME=' .env 2>/dev/null | cut -d= -f2-)}
DB_PASSWORD=${DB_PASSWORD:-$(grep '^DB_PASSWORD=' .env 2>/dev/null | cut -d= -f2-)}
# .env values can be wrapped in quotes (DB_PASSWORD="...") - strip them, or the yaml below breaks
SQL_CONN=${SQL_CONN#\"}; SQL_CONN=${SQL_CONN%\"}
DB_PASSWORD=${DB_PASSWORD#\"}; DB_PASSWORD=${DB_PASSWORD%\"}
if [ -z "$SQL_CONN" ] || [ -z "$DB_PASSWORD" ]; then
    echo "need CLOUD_SQL_CONNECTION_NAME + DB_PASSWORD in shell or .env"; exit 1
fi

CMD="python llm_parse.py --prompt prompts/prompt_v4.py --adapter $ADAPTER $*"
# 1. start the proxy in the background (logs in as the job's service account -> needs cloud sql client role)
# 2. wait a few secs for it to listen on 127.0.0.1:5432
# 3. tag (llm_parse.py prints time per criterion at the end -> cost estimate for the full run)
ARGS="\"bash\", \"-c\", \"cloud-sql-proxy --port 5432 $SQL_CONN & sleep 5; exec $CMD\""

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
        # qwen download cache: ~/.cache isn't writable in the vertex container -> use /tmp
        # (same fix as the pipeline in src/workflow/cli.py)
        - {name: HF_HOME, value: "/tmp/huggingface"}
        # same gpu fix as training: torch finds vertex's gpu driver here
        - {name: LD_LIBRARY_PATH, value: "/usr/local/nvidia/lib64:/usr/local/nvidia/lib"}
serviceAccount: $SA
EOF

echo "submitting $NAME: image $TAG, extra args: ${*:-none}, region $REGION"
gcloud ai custom-jobs create --project=$PROJECT --region=$REGION --display-name=$NAME --config="$CONFIG"
echo "check: gcloud ai custom-jobs list --region $REGION --filter=\"displayName=$NAME\""
