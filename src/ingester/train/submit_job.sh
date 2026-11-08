#!/bin/bash
# submit_job.sh - submit 1 lora training run (train/task.py) to vertex ai on a t4 gpu
# the job runs the ingester-train image (ingester image + llm + train uv groups), saves the
# adapter to gs://ac215-triage-data/train/runs/<name>/model/, logs to the team w&b project.
# vertex starts a machine, runs task.py, deletes the machine when it ends -> nothing left running
#
# run from the repo root (needs gcloud login + WANDB_API_KEY in .env or your shell):
#   test run:  bash src/ingester/train/submit_job.sh 92aea6d 500 --max-steps 10
#   full run:  bash src/ingester/train/submit_job.sh 92aea6d 500
#   args: <image tag = git commit> <n_train> [any extra task.py args]
set -e
if [ $# -lt 2 ]; then
    echo "usage: submit_job.sh <image tag> <n_train> [extra task.py args]"; exit 1
fi
TAG=$1; N=$2; shift 2

PROJECT=ac215-triage
REGION=${REGION:-us-central1}  # t4 quota: 1 in us-central1, 1 in us-east1 (REGION=us-east1 for a 2nd run at once)
BUCKET=ac215-triage-data
IMG=us-central1-docker.pkg.dev/$PROJECT/triage-artifact-repo/ingester-train:$TAG
SA=triage-service-acc@$PROJECT.iam.gserviceaccount.com
NAME=qwen-lora-n$N-$(date +%m%d-%H%M)
[ $# -gt 0 ] && NAME=$NAME-test  # extra args (e.g. --max-steps) = not a real run

# w&b key from shell, else from .env - never printed or committed
WANDB_API_KEY=${WANDB_API_KEY:-$(grep '^WANDB_API_KEY=' .env 2>/dev/null | cut -d= -f2-)}
if [ -z "$WANDB_API_KEY" ]; then
    echo "no WANDB_API_KEY in shell or .env"; exit 1
fi

# task.py command; bucket is mounted in the job at /gcs/<bucket>
CMD="python train/task.py --labels /gcs/$BUCKET/train/labels_v4.csv --n-train $N $*"
# first print the gpu the job got (nvidia-smi comes w the mounted driver) -> shows in the job logs
ARGS="\"bash\", \"-c\", \"ls /usr/local/nvidia/lib64 | head -3; /usr/local/nvidia/bin/nvidia-smi || echo no nvidia-smi; exec $CMD\""

# job config in a temp file (has the w&b key), deleted on exit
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
        - {name: WANDB_API_KEY, value: "$WANDB_API_KEY"}
        - {name: WANDB_ENTITY, value: "sarumu2421-harvard-university"}
        - {name: WANDB_PROJECT, value: "ac215-triage"}
        # vertex mounts the gpu driver at /usr/local/nvidia - our python-slim image doesn't
        # look there (nvidia's cuda images set this), so torch couldn't find the gpu w/o it
        - {name: LD_LIBRARY_PATH, value: "/usr/local/nvidia/lib64:/usr/local/nvidia/lib"}
        # less wasted gpu memory between different-length examples (n500 run hit the t4's 15gb limit,
        # recovered, but the bigger runs see more of the longest examples)
        - {name: PYTORCH_CUDA_ALLOC_CONF, value: "expandable_segments:True"}
serviceAccount: $SA
baseOutputDirectory:
  outputUriPrefix: gs://$BUCKET/train/runs/$NAME
EOF

echo "submitting $NAME: image $TAG, n_train $N, extra args: ${*:-none}, region $REGION"
gcloud ai custom-jobs create --project=$PROJECT --region=$REGION --display-name=$NAME --config="$CONFIG"
echo "adapter -> gs://$BUCKET/train/runs/$NAME/model/"
echo "check: gcloud ai custom-jobs list --region $REGION --filter=\"displayName=$NAME\""
