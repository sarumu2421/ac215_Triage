# predict_qwen.py - run qwen on every eval criterion (dev 50 + test 100) and save its types
# as 0/1 columns, the same shape as our hand labels, so score_qwen.py can compare them.
# qwen replies w a list of type names ({"types": ["negation", "temporal"], ...}) -
# this turns that into negation=1, temporal=1, numeric=0, ... (blank if the json was invalid)
# reads the eval csvs, not the database: most eval criteria are from trials that were never loaded
#
# run (from src/ingester):
#   uv run --group llm python eval/predict_qwen.py                                 -> prompt v2 (llm_parse.py)
#   uv run --group llm python eval/predict_qwen.py --prompt prompts/prompt_v3.py   -> any prompt file w
#                                                    PROMPT_VERSION + SYSTEM_PROMPT in it (one per version in prompts/)
#   fine-tuned: uv run --group llm --group train python eval/predict_qwen.py --prompt prompts/prompt_v4.py \
#                 --adapter train/adapters/qwen-lora-n500-1107-1740   -> predictions/qwen_v4_lora_n500.csv
#     (a lora adapter dir from task.py - copy it down from the bucket first:
#      gcloud storage cp -r gs://ac215-triage-data/train/runs/<run>/model train/adapters/<run>)
#     use the prompt the adapter was trained w (v4) - same input at train + predict time
#   add --limit 3 to try a few rows first
#   other folders (the vertex pipeline reads/writes the bucket through its /gcs mount):
#     --eval-dir <folder>  where criterion_labels.csv + criterion_labels_batch2.csv are (default <repo>/data/eval)
#     --out-dir <folder>   where to write qwen_<version>.csv (default eval/predictions)
#     e.g. ... --eval-dir /gcs/ac215-triage-data/eval --out-dir /gcs/ac215-triage-data/pipeline_runs/<run id>/predictions
#     (the pipeline gives every run its own folder, so the output never already has all 150 rows)
# saves each row as it goes + skips rows already done, so a rerun picks up where it stopped
import csv
import importlib.util
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import llm_parse # noqa: E402
from llm_parse import TYPES, parse_output # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "eval"))
#same splits as score_qwen.py. predict on both (labels not needed), score separately
#file names inside the eval folder (default EVAL_DIR, or --eval-dir)
SPLIT_FILES = {
    "dev": "criterion_labels.csv", # original 50
    "test": "criterion_labels_batch2.csv", # new 100
}
OUT_DIR = os.path.join(HERE, "predictions") # default, or --out-dir

LABEL_COLS = ["negation", "temporal", "numeric", "demographic", "administrative"]
OUT_COLS = ["criterion_id", "split"] + LABEL_COLS + ["valid_json", "model", "prompt_version", "raw_output"]


def load_prompt(path):
    # no --prompt -> v2, the prompt in llm_parse.py. else load PROMPT_VERSION + SYSTEM_PROMPT from the file
    if path is None:
        return llm_parse.PROMPT_VERSION, llm_parse.SYSTEM_PROMPT
    spec = importlib.util.spec_from_file_location("prompt", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PROMPT_VERSION, mod.SYSTEM_PROMPT


def to_row(c, data, raw, model_name, version):
    # qwen's type list -> 0/1 per type
    # invalid json -> blank types (scores as "tagged nothing")
    types = data["types"] if data else None
    return {"criterion_id": c["criterion_id"], "split": c["split"],
            **{t: (int(t in types) if data else "") for t in LABEL_COLS},
            "valid_json": int(data is not None), "model": model_name,
            "prompt_version": version, "raw_output": raw}


def eval_criteria(eval_dir):
    # every criterion in the eval csvs, w/which split it's from
    rows = []
    for split, filename in SPLIT_FILES.items():
        path = os.path.join(eval_dir, filename)
        if not os.path.exists(path):
            print(f"skipping {split}: {path} not found")
            continue
        with open(path, newline="") as f:
            rows += [{"criterion_id": r["criterion_id"], "text": r["text"], "split": split}
                     for r in csv.DictReader(f)]
    return rows


def already_done(out_path):
    if not os.path.exists(out_path):
        return set()
    with open(out_path, newline="") as f:
        return {r["criterion_id"] for r in csv.DictReader(f)}


if __name__ == "__main__":
    assert set(LABEL_COLS) == TYPES # label columns must match types qwen can say

    prompt_path = sys.argv[sys.argv.index("--prompt") + 1] if "--prompt" in sys.argv else None
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    adapter = sys.argv[sys.argv.index("--adapter") + 1] if "--adapter" in sys.argv else None
    eval_dir = sys.argv[sys.argv.index("--eval-dir") + 1] if "--eval-dir" in sys.argv else EVAL_DIR
    out_dir = sys.argv[sys.argv.index("--out-dir") + 1] if "--out-dir" in sys.argv else OUT_DIR
    version, system_prompt = load_prompt(prompt_path)

    # one file per prompt version, e.g. predictions/qwen_v2.csv
    # fine-tuned: + adapter size, e.g. predictions/qwen_v4_lora_n500.csv
    name = f"qwen_{version}"
    if adapter:
        with open(os.path.join(adapter, "train_config.json")) as f:
            train_config = json.load(f)
        if train_config["prompt_version"] != version:
            sys.exit(f"adapter was trained w prompt {train_config['prompt_version']}, not {version} - pass that --prompt")
        name += f"_lora_n{train_config['n_train']}"
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{name}.csv")
    done = already_done(out_path)
    todo = [c for c in eval_criteria(eval_dir) if c["criterion_id"] not in done][:limit]
    if not todo:
        sys.exit(f"nothing to do - every eval criterion is already in {out_path}")

    # imported here so the rest of the file works w/o torch installed
    from try_qwen import MODEL_NAME, ask, load_model

    # only load the model (~3gb, a few seconds) once we know there's work to do
    tok, model, device = load_model()
    model_name = MODEL_NAME
    if adapter:
        from peft import PeftModel
        # lora weights on top of base qwen, then merged in -> same speed as plain qwen
        model = PeftModel.from_pretrained(model, adapter).merge_and_unload()
        model.eval()
        model_name = f"{MODEL_NAME}+lora_n{train_config['n_train']}"
    print(f"predicting {len(todo)} criteria ({len(done)} already done) w {model_name} "
          f"+ prompt {version} on {device} -> {out_path}")

    n_valid = 0
    new_file = not os.path.exists(out_path)
    with open(out_path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUT_COLS)
        if new_file:
            w.writeheader()
        for c in todo:
            # same input + settings as llm_parse.py, so scores match what the app would show
            raw = ask(tok, model, device, f"criterion: {c['text']}", system=system_prompt, max_new_tokens=400)
            data = parse_output(raw)
            w.writerow(to_row(c, data, raw, model_name, version))
            f.flush() # save each row right away, so crash keeps finished work
            n_valid += data is not None
            print(f"[{c['criterion_id']}] {c['text'][:70]}\n  -> {json.dumps(data['types']) if data else 'INVALID'}")

    print(f"\npredicted {len(todo)}, valid json {n_valid}/{len(todo)} -> {out_path}")
