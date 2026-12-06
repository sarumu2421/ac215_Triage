#!/bin/bash
# docker-shell.sh - build the workflow image + open a shell in it (same as the class's
# src/workflow/docker-shell.sh). inside, run e.g. `python cli.py --score`
# run from src/workflow:  sh docker-shell.sh

set -e

export IMAGE_NAME="triage-workflow"
export BASE_DIR=$(pwd)
# the gcp key lives outside the repo, in secrets/ next to ac215_Triage/
export SECRETS_DIR=$(pwd)/../../../secrets/
export GCP_PROJECT="ac215-triage"
export GCS_BUCKET_NAME="ac215-triage-data"
# the pipeline steps run as this account (and the key below is for it too)
export GCS_SERVICE_ACCOUNT="triage-service-acc@ac215-triage.iam.gserviceaccount.com"
export GCP_REGION="us-central1"
# the image every pipeline step runs: ingester code + llm/train/eval groups, built by
# src/ingester/cloudbuild.yaml. tag = the commit it was built from - update after a rebuild
export INGESTER_IMAGE="us-central1-docker.pkg.dev/ac215-triage/triage-artifact-repo/ingester-train:d0a71b8"
# key file in secrets/ (same one .env's GOOGLE_APPLICATION_CREDENTIALS points to). each of us has
# our own key file for the same account: default = this one, or pass yours:
#   GCP_KEY_FILE=<your key>.json sh docker-shell.sh
export GCP_KEY_FILE=${GCP_KEY_FILE:-ac215-triage-f44ba2d128d5.json}

# w&b key for the score step: from your shell, else from the repo's .env - never printed or committed
export WANDB_API_KEY=${WANDB_API_KEY:-$(grep '^WANDB_API_KEY=' ../../.env 2>/dev/null | cut -d= -f2- | tr -d '"')}
if [ -z "$WANDB_API_KEY" ]; then
    echo "warning: no WANDB_API_KEY in your shell or ../../.env - the score step can't log to w&b"
fi

# Build the image (for this machine's architecture - it only runs here, never on vertex)
docker build -t $IMAGE_NAME -f Dockerfile .

# Run the container w the code mounted (edits to cli.py show up w/o a rebuild) + the secrets folder
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-v "$SECRETS_DIR":/secrets \
-e GOOGLE_APPLICATION_CREDENTIALS=/secrets/$GCP_KEY_FILE \
-e GCP_PROJECT=$GCP_PROJECT \
-e GCS_BUCKET_NAME=$GCS_BUCKET_NAME \
-e GCS_SERVICE_ACCOUNT=$GCS_SERVICE_ACCOUNT \
-e GCP_REGION=$GCP_REGION \
-e INGESTER_IMAGE=$INGESTER_IMAGE \
-e WANDB_API_KEY \
$IMAGE_NAME
