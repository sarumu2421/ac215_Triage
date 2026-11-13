"""
cli.py - compile + submit our Vertex AI (Agent Platform) Pipelines. same structure as the class's
src/workflow/cli.py: one function per pipeline, each builds the steps w the kubeflow pipelines (kfp)
dsl, compiles them to a yaml file, and submits that yaml as a PipelineJob.

every step runs our ingester-train image (INGESTER_IMAGE) - it already has the eval scripts.
steps read + write the bucket through vertex's /gcs/<bucket> mount (like train/task.py does).
each run writes to its own folder: gs://<bucket>/pipeline_runs/<run id>/

run inside the workflow container (sh docker-shell.sh):
    python cli.py --pipeline  predict -> score, the full eval workflow (t4 gpu for predict)
    python cli.py --predict   just predict: qwen on the 150 eval criteria -> predictions csv
    python cli.py --score     just score an existing predictions file (no gpu) -> scores.csv + w&b run
"""

import argparse
import os
import random
import string

import google.cloud.aiplatform as aip
from kfp import compiler, dsl

# settings from docker-shell.sh
GCP_PROJECT = os.environ["GCP_PROJECT"]
GCP_REGION = os.environ["GCP_REGION"]
GCS_BUCKET_NAME = os.environ["GCS_BUCKET_NAME"]
GCS_SERVICE_ACCOUNT = os.environ["GCS_SERVICE_ACCOUNT"]
INGESTER_IMAGE = os.environ["INGESTER_IMAGE"]
WANDB_API_KEY = os.environ.get("WANDB_API_KEY", "")

BUCKET_URI = f"gs://{GCS_BUCKET_NAME}"
# where vertex keeps each run's pipeline files
PIPELINE_ROOT = f"{BUCKET_URI}/pipeline_root/root"

# the same bucket, as the steps see it (vertex mounts gs://<bucket> at /gcs/<bucket>)
GCS_MOUNT = f"/gcs/{GCS_BUCKET_NAME}"
# hand labels: criterion_labels.csv (dev 50) + criterion_labels_batch2.csv (test 100)
EVAL_DIR = f"{GCS_MOUNT}/eval"
# an existing predictions file, uploaded once - lets --score test scoring w/o running qwen
TEST_PREDICTIONS = f"{GCS_MOUNT}/eval/predictions/qwen_v4.csv"

# predict settings: which prompt file (inside the image, src/ingester/prompts/) qwen gets
PREDICT_PROMPT = "prompts/prompt_v4.py"
# optional fine-tuned lora adapter (a train/task.py output folder in the bucket), e.g.
#   f"{GCS_MOUNT}/train/runs/qwen-lora-n500-1107-1740/model"   (needs PREDICT_PROMPT = the prompt it was trained w)
# None = base qwen
ADAPTER = None


def generate_uuid(length: int = 8) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


def run_dir(run_id: str) -> str:
    # every pipeline run writes to its own folder, so outputs never mix w an earlier run's
    return f"{GCS_MOUNT}/pipeline_runs/{run_id}"


# ---------- the steps (shared by --predict, --score and --pipeline) ----------

def predict_step(out_dir: str):
    # Define a Container Component
    # runs our ingester-train image. command=[] keeps the image's ENTRYPOINT (docker-entrypoint.sh),
    # which runs the args as a command - so inside the container this runs:
    #   python eval/predict_qwen.py --prompt prompts/prompt_v4.py --eval-dir ... --out-dir ...
    # (one item per flag / value: the entrypoint passes them through as given)
    # out_dir is new for every run, so it never already has all 150 rows -> normal full run
    @dsl.container_component
    def predict_criteria():
        args = [
            "python", "eval/predict_qwen.py",
            "--prompt", PREDICT_PROMPT,
            "--eval-dir", EVAL_DIR,
            "--out-dir", out_dir,
        ]
        if ADAPTER:
            args += ["--adapter", ADAPTER]
        container_spec = dsl.ContainerSpec(
            image=INGESTER_IMAGE,
            command=[],  # empty = use the image's ENTRYPOINT
            args=args,
        )
        return container_spec

    return (
        predict_criteria()
        .set_display_name("Predict")
        # qwen2.5-1.5b on 1 t4 gpu + ~n1-standard-4 (same as train/submit_job.sh)
        .set_accelerator_type("NVIDIA_TESLA_T4")
        .set_accelerator_limit(1)
        .set_cpu_limit("4")
        .set_memory_limit("15G")
        # vertex mounts the gpu driver at /usr/local/nvidia - our python-slim image doesn't
        # look there, so torch can't find the gpu w/o this (same fix as train/submit_job.sh)
        .set_env_variable(name="LD_LIBRARY_PATH", value="/usr/local/nvidia/lib64:/usr/local/nvidia/lib")
        # hugging face caches the downloaded qwen weights in ~/.cache by default, which isn't
        # writable in the pipeline step (PermissionError) -> use /tmp, writable for any user
        .set_env_variable(name="HF_HOME", value="/tmp/huggingface")
    )


def score_step(predictions: str, scores_path: str):
    # Define a Container Component
    # same image, running score_qwen.py through bash so `predictions` can be a pattern like
    # <run folder>/predictions/*.csv - predict's file name depends on its settings (qwen_v4.csv,
    # or qwen_v4_lora_n500.csv w an adapter), and the run folder only ever has the 1 file it wrote
    @dsl.container_component
    def score_predictions():
        container_spec = dsl.ContainerSpec(
            image=INGESTER_IMAGE,
            command=[],  # empty = use the image's ENTRYPOINT
            args=[
                "bash", "-c",
                f"python eval/score_qwen.py {predictions} --eval-dir {EVAL_DIR} --scores {scores_path} --wandb",
            ],
        )
        return container_spec

    return (
        score_predictions()
        .set_display_name("Score")
        # w&b key for the score step. note: env vars show in the run's details in the console
        .set_env_variable(name="WANDB_API_KEY", value=WANDB_API_KEY)
    )


def submit(pipeline_func, name: str, run_id: str):
    # Build yaml file for pipeline (score steps have the w&b key in it - *.yaml is git-ignored here)
    package_path = f"{name}.yaml"
    compiler.Compiler().compile(pipeline_func, package_path=package_path)

    # Submit job to Vertex AI
    aip.init(project=GCP_PROJECT, location=GCP_REGION, staging_bucket=BUCKET_URI)

    DISPLAY_NAME = f"triage-{name}-{run_id}"
    job = aip.PipelineJob(
        display_name=DISPLAY_NAME,
        template_path=package_path,
        pipeline_root=PIPELINE_ROOT,
        enable_caching=False,
    )

    print(f"submitting {DISPLAY_NAME}: outputs -> gs://{GCS_BUCKET_NAME}/pipeline_runs/{run_id}/")
    job.run(service_account=GCS_SERVICE_ACCOUNT)


# ---------- the pipelines ----------

def predict():
    print("predict()")
    run_id = generate_uuid()

    # Define a Pipeline
    @dsl.pipeline
    def predict_pipeline():
        predict_step(out_dir=f"{run_dir(run_id)}/predictions")

    submit(predict_pipeline, "predict", run_id)


def score():
    print("score()")
    run_id = generate_uuid()

    # Define a Pipeline
    @dsl.pipeline
    def score_pipeline():
        score_step(predictions=TEST_PREDICTIONS, scores_path=f"{run_dir(run_id)}/scores.csv")

    submit(score_pipeline, "score", run_id)


def pipeline():
    print("pipeline()")
    run_id = generate_uuid()

    # Define a Pipeline: predict, then score what predict just wrote (same run folder)
    @dsl.pipeline
    def eval_pipeline():
        # Predict
        predict_task = predict_step(out_dir=f"{run_dir(run_id)}/predictions")
        # Score
        score_step(
            predictions=f"{run_dir(run_id)}/predictions/*.csv",
            scores_path=f"{run_dir(run_id)}/scores.csv",
        ).after(predict_task)

    submit(eval_pipeline, "pipeline", run_id)


def main(args=None):
    print("CLI Arguments:", args)

    if args.predict:
        predict()

    if args.score:
        score()

    if args.pipeline:
        pipeline()


if __name__ == "__main__":
    # Generate the inputs arguments parser
    # if you type into the terminal 'python cli.py --help', it will provide the description
    parser = argparse.ArgumentParser(description="Workflow CLI")

    parser.add_argument(
        "--predict",
        action="store_true",
        help="Run just the Predict step (qwen on a t4 gpu)",
    )
    parser.add_argument(
        "--score",
        action="store_true",
        help="Run just the Score step on an existing predictions file",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="Eval pipeline: Predict -> Score",
    )

    args = parser.parse_args()

    main(args)
