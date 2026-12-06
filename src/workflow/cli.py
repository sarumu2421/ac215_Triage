"""
cli.py - compile + submit our Vertex AI (Agent Platform) Pipelines. same structure as the class's
src/workflow/cli.py: one function per pipeline, each builds the steps w the kubeflow pipelines (kfp)
dsl, compiles them to a yaml file, and submits that yaml as a PipelineJob.

every step runs our ingester-train image (INGESTER_IMAGE) - it already has the eval scripts.
steps read + write the bucket through vertex's /gcs/<bucket> mount (like train/task.py does).
each run writes to its own folder: gs://<bucket>/pipeline_runs/<run id>/

run inside the workflow container (sh docker-shell.sh):
    python cli.py --train     just train: lora fine-tune qwen (t4 gpu) -> adapter in <run folder>/model
                              --n-train N (default 1500), --max-steps 2 = quick test run
    python cli.py --retrain   train -> predict w the new adapter -> score -> gate (promotes to production/
                              only if test macro f1 passes). same --n-train / --max-steps
    python cli.py --gate      just the gate on an existing run folder (--run, default ms3's n1500), no gpu
    python cli.py --pipeline  predict -> score, the full eval workflow (t4 gpu for predict)
    python cli.py --predict   just predict: qwen on the 150 eval criteria -> predictions csv
    python cli.py --score     just score an existing predictions file (no gpu) -> scores.csv + w&b run
    add --no-wait to any of these to submit + exit w/o waiting (the github action does this)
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

# train settings: gemini v4 labels for the training set (data/train in dvc, copied to the bucket -
# same file train/submit_job.sh uses). task.py takes the first --n-train rows
TRAIN_LABELS = f"{GCS_MOUNT}/train/labels_v4.csv"

# gate: the served adapter + its test macro f1 (metrics.json). gate.py promotes a new adapter here
# only if it passes (f1 >= 0.90 and >= production f1 - 0.02, see src/ingester/eval/gate.py)
PRODUCTION_DIR = f"{GCS_MOUNT}/production"


def generate_uuid(length: int = 8) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


def run_dir(run_id: str) -> str:
    # every pipeline run writes to its own folder, so outputs never mix w an earlier run's
    return f"{GCS_MOUNT}/pipeline_runs/{run_id}"


# ---------- the steps (shared by --train, --retrain, --predict, --score and --pipeline) ----------

def train_step(model_dir: str, n_train: int, max_steps: int | None = None):
    # Define a Container Component
    # lora fine-tune qwen on the first n_train labeled criteria. inside the container this runs
    # (same command as train/submit_job.sh, which runs it as a vertex custom job instead):
    #   python train/task.py --labels ... --n-train 1500 --out <run folder>/model
    # task.py saves the adapter + train_config.json (prompt version, n_train) to model_dir
    @dsl.container_component
    def train_qwen():
        args = [
            "python", "train/task.py",
            "--labels", TRAIN_LABELS,
            "--n-train", str(n_train),
            "--out", model_dir,
        ]
        if max_steps:  # stop after a few updates = quick test run (a bad model on purpose)
            args += ["--max-steps", str(max_steps)]
        container_spec = dsl.ContainerSpec(
            image=INGESTER_IMAGE,
            command=[],  # empty = use the image's ENTRYPOINT
            args=args,
        )
        return container_spec

    return (
        train_qwen()
        .set_display_name("Train")
        # 1 t4 gpu + ~n1-standard-4, same as predict + train/submit_job.sh (n1500 took 82 min in ms3)
        .set_accelerator_type("NVIDIA_TESLA_T4")
        .set_accelerator_limit(1)
        .set_cpu_limit("4")
        .set_memory_limit("15G")
        # same gpu driver + hugging face cache fixes as predict_step
        .set_env_variable(name="LD_LIBRARY_PATH", value="/usr/local/nvidia/lib64:/usr/local/nvidia/lib")
        .set_env_variable(name="HF_HOME", value="/tmp/huggingface")
        # less wasted gpu memory between different-length examples (from submit_job.sh)
        .set_env_variable(name="PYTORCH_CUDA_ALLOC_CONF", value="expandable_segments:True")
        # w&b: training loss chart, same team project as submit_job.sh's runs
        .set_env_variable(name="WANDB_API_KEY", value=WANDB_API_KEY)
        .set_env_variable(name="WANDB_ENTITY", value="sarumu2421-harvard-university")
        .set_env_variable(name="WANDB_PROJECT", value="ac215-triage")
    )


def predict_step(out_dir: str, adapter: str | None = ADAPTER):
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
        # adapter = a lora folder (default: ADAPTER above; --retrain passes the one train just saved)
        if adapter:
            args += ["--adapter", adapter]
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


def gate_step(scores_path: str, model_dir: str):
    # Define a Container Component
    # same image, runs the deploy gate on this run's scores:
    #   python eval/gate.py --scores <run>/scores.csv --model <run>/model --production /gcs/<bucket>/production
    # PASS -> copies the adapter into production/ (step green). BLOCKED -> exit 1 (step red), copies nothing
    @dsl.container_component
    def gate_model():
        container_spec = dsl.ContainerSpec(
            image=INGESTER_IMAGE,
            command=[],  # empty = use the image's ENTRYPOINT
            args=[
                "python", "eval/gate.py",
                "--scores", scores_path,
                "--model", model_dir,
                "--production", PRODUCTION_DIR,
            ],
        )
        return container_spec

    # no gpu: reads 2 small files + maybe copies the ~70mb adapter
    return gate_model().set_display_name("Gate")


# --no-wait: submit + return right away instead of waiting for the run to finish (the github action
# uses it, so it doesn't sit ~2h on our free actions minutes - the result shows in vertex)
WAIT = True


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
    if WAIT:
        job.run(service_account=GCS_SERVICE_ACCOUNT)
    else:
        job.submit(service_account=GCS_SERVICE_ACCOUNT)
        # submit() already prints the console link ("View Pipeline Job: ...")
        print("submitted, not waiting - result (gate pass / blocked) shows in vertex")


# ---------- the pipelines ----------

def train(n_train: int, max_steps: int | None):
    print(f"train(n_train={n_train}, max_steps={max_steps})")
    run_id = generate_uuid()

    # Define a Pipeline: just the train step, adapter -> <run folder>/model
    @dsl.pipeline
    def train_pipeline():
        train_step(model_dir=f"{run_dir(run_id)}/model", n_train=n_train, max_steps=max_steps)

    submit(train_pipeline, "train", run_id)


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


def retrain(n_train: int, max_steps: int | None):
    print(f"retrain(n_train={n_train}, max_steps={max_steps})")
    run_id = generate_uuid()
    model_dir = f"{run_dir(run_id)}/model"

    # Define a Pipeline: train -> predict w the new adapter -> score -> gate, all in one run folder
    @dsl.pipeline
    def retrain_pipeline():
        # Train: adapter -> <run folder>/model
        train_task = train_step(model_dir=model_dir, n_train=n_train, max_steps=max_steps)
        # Predict: the new adapter tags the 150 eval criteria (waits for train)
        predict_task = predict_step(
            out_dir=f"{run_dir(run_id)}/predictions",
            adapter=model_dir,
        ).after(train_task)
        # Score: F1 vs our hand labels (waits for predict)
        score_task = score_step(
            predictions=f"{run_dir(run_id)}/predictions/*.csv",
            scores_path=f"{run_dir(run_id)}/scores.csv",
        ).after(predict_task)
        # Gate: promote the new adapter to production/ only if it passes (waits for score)
        gate_step(
            scores_path=f"{run_dir(run_id)}/scores.csv",
            model_dir=model_dir,
        ).after(score_task)

    submit(retrain_pipeline, "retrain", run_id)


def gate(run: str):
    # gate an already trained + scored run (no gpu, ~5 min). run = its folder in the bucket, e.g.
    # train/runs/qwen-lora-n1500-1107-1807 (needs <run>/model + <run>/scores.csv)
    print(f"gate(run={run})")
    run_id = generate_uuid()

    # Define a Pipeline: just the Gate step
    @dsl.pipeline
    def gate_pipeline():
        gate_step(
            scores_path=f"{GCS_MOUNT}/{run}/scores.csv",
            model_dir=f"{GCS_MOUNT}/{run}/model",
        )

    submit(gate_pipeline, "gate", run_id)


def main(args=None):
    print("CLI Arguments:", args)
    global WAIT
    WAIT = not args.no_wait

    if args.train:
        train(args.n_train, args.max_steps)

    if args.retrain:
        retrain(args.n_train, args.max_steps)

    if args.gate:
        gate(args.run)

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
        "--train",
        action="store_true",
        help="Run just the Train step (lora fine-tune qwen on a t4 gpu)",
    )
    parser.add_argument(
        "--retrain",
        action="store_true",
        help="Retrain pipeline: Train -> Predict (new adapter) -> Score -> Gate",
    )
    parser.add_argument(
        "--n-train",
        type=int,
        default=1500,
        help="how many labeled criteria to train on (first N rows; ms3's served model = 1500)",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="stop training after this many updates (quick test run, e.g. 2)",
    )
    parser.add_argument(
        "--gate",
        action="store_true",
        help="Run just the Gate step on an existing run folder (--run)",
    )
    parser.add_argument(
        "--run",
        default="train/runs/qwen-lora-n1500-1107-1807",
        help="for --gate: run folder in the bucket w model/ + scores.csv (default = ms3's served n1500)",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="submit the run + exit, don't wait for it to finish (used by the github action)",
    )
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
