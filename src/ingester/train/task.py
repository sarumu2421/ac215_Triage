# task.py - lora fine-tune qwen 1.5b on the gemini-labeled training set (train_v1)
# input = same as the app + predict_qwen: system prompt v4 + "criterion: <text>"
# target = gemini's json for that criterion ({"types": [...], "items": [...]}), so the
#   fine-tuned qwen answers in the format parse_output already checks
# lora = freeze qwen's 1.5b weights, train small extra matrices (~1% of params) on top.
#   output is just those matrices (the "adapter", ~70mb), loaded on top of base qwen to predict
# loss only on the answer tokens (prompt tokens masked w -100), so it learns to answer, not to copy the prompt
#
# smaller runs = first N rows of labels_v4.csv (--n-train 500 / 1000 / 1500), every size a subset of the next
#
# run (from src/ingester):
#   smoke test: uv run --group llm --group train python train/task.py --n-train 8 --max-steps 2 --no-wandb
#   vertex:     python train/task.py --labels /gcs/<bucket>/train/labels_v4.csv --n-train 500
#     (vertex mounts buckets at /gcs/<bucket>, + sets AIP_MODEL_DIR = where to save the adapter)
import argparse
import csv
import json
import os
import random
import sys
import time

import torch
from peft import LoraConfig, get_peft_model

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "prompts"))
from prompt_v4 import PROMPT_VERSION, SYSTEM_PROMPT
from try_qwen import MODEL_NAME, pick_device

SEED = 3150  # same seed as make_train_set.py
DEFAULT_LABELS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "train", "labels_v4.csv"))


def get_args():
    p = argparse.ArgumentParser()
    p.add_argument("--labels", default=DEFAULT_LABELS)
    p.add_argument("--n-train", type=int, default=1500, help="use the first N rows")
    p.add_argument("--epochs", type=int, default=2)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--grad-accum", type=int, default=8, help="examples per weight update")
    p.add_argument("--max-steps", type=int, default=None, help="stop early (smoke test)")
    p.add_argument("--out", default=None, help="where to save adapter (default: AIP_MODEL_DIR on vertex)")
    p.add_argument("--no-wandb", action="store_true")
    return p.parse_args()


def out_dir(args):
    # vertex gives AIP_MODEL_DIR as gs://bucket/path - write through the /gcs mount instead
    out = args.out or os.environ.get("AIP_MODEL_DIR") or os.path.join(HERE, "adapters", f"qwen_lora_n{args.n_train}")
    return out.replace("gs://", "/gcs/", 1)


def load_rows(path, n):
    # first n rows of the gemini labels (file is in make_train_set.py's random order)
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) < n:
        sys.exit(f"only {len(rows)} rows in {path}, asked for {n}")
    return rows[:n]


def build_example(tok, text, raw):
    # prompt = exactly what ask() in try_qwen.py sends at predict time
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"criterion: {text}"}]
    prompt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    # ensure_ascii=False -> "≥" stays "≥" (gemini's raw has "≥"), matches how criteria are written
    target = json.dumps(json.loads(raw), ensure_ascii=False) + tok.eos_token  # eos = "<|im_end|>", teaches it to stop
    prompt_ids = tok(prompt, add_special_tokens=False)["input_ids"]
    target_ids = tok(target, add_special_tokens=False)["input_ids"]
    # -100 = ignored by the loss -> only learn the answer
    return torch.tensor([prompt_ids + target_ids]), torch.tensor([[-100] * len(prompt_ids) + target_ids])


def main():
    args = get_args()
    random.seed(SEED)
    torch.manual_seed(SEED)
    out = out_dir(args)
    rows = load_rows(args.labels, args.n_train)

    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = pick_device()
    # on vertex w/o a working gpu -> stop now, don't train for hours on cpu. custom jobs set
    # AIP_MODEL_DIR; pipeline steps (src/workflow/cli.py) don't, but they save to the /gcs mount
    on_vertex = os.environ.get("AIP_MODEL_DIR") or out.startswith("/gcs/")
    if on_vertex and device != "cuda":
        sys.exit(f"no gpu on vertex (torch {torch.__version__}, cuda build {torch.version.cuda}) - check driver")
    if device == "cuda":
        print(f"gpu: {torch.cuda.get_device_name(0)}, torch {torch.__version__}, cuda {torch.version.cuda}")
    tok = AutoTokenizer.from_pretrained(MODEL_NAME)
    # gpu: frozen base weights in fp16 (half the memory - fp32 nearly ran out on the t4's 15gb in
    # the test job), autocast does the math in fp16 (t4 has no bf16). peft keeps the lora weights
    # we train in fp32 (checked below). cpu/mps: everything fp32
    base_dtype = torch.float16 if device == "cuda" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(MODEL_NAME, dtype=base_dtype).to(device)
    # don't keep every layer's activations - recompute in backward. slower, but the ~1.8k token
    # prompt wouldn't fit in t4 memory otherwise
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()

    lora = LoraConfig(r=args.lora_r, lora_alpha=2 * args.lora_r, lora_dropout=0.05, task_type="CAUSAL_LM",
                      target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()
    # fp16 trainable weights would break the grad scaler + lose precision -> must be fp32
    assert all(p.dtype == torch.float32 for p in model.parameters() if p.requires_grad), "lora weights not fp32"

    examples = [build_example(tok, r["text"], r["raw"]) for r in rows]
    total_steps = args.epochs * len(examples) // args.grad_accum
    if args.max_steps:
        total_steps = min(total_steps, args.max_steps)
    total_steps = max(total_steps, 1)
    print(f"{len(examples)} examples, {args.epochs} epochs, {total_steps} updates on {device} -> {out}")

    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    # lr: warm up over the first 5% of updates, then straight line down to 0
    warmup = max(1, total_steps // 20)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min((s + 1) / warmup, max(0.0, (total_steps - s) / max(1, total_steps - warmup))))
    use_amp = device == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    config = {"model": MODEL_NAME, "prompt_version": PROMPT_VERSION, "train_data": "train_v1", "base_dtype": str(base_dtype),
              "label_model": rows[0]["model"], "n_train": len(examples), "epochs": args.epochs, "lr": args.lr,
              "lora_r": args.lora_r, "grad_accum": args.grad_accum, "total_steps": total_steps, "seed": SEED}
    run = None
    if not args.no_wandb:
        import wandb  # needs WANDB_API_KEY in env
        run = wandb.init(project=os.environ.get("WANDB_PROJECT", "triage-qwen"),
                         name=f"qwen_lora_n{len(examples)}", job_type="train", config=config)

    model.train()
    step, start = 0, time.time()
    while step < total_steps:
        random.shuffle(examples)  # new order each epoch (seeded)
        for i in range(0, len(examples) - args.grad_accum + 1, args.grad_accum):
            # grad accumulation: 1 example at a time (no padding needed), update after grad_accum of them
            loss_sum = 0.0
            for input_ids, labels in examples[i:i + args.grad_accum]:
                with torch.autocast("cuda", dtype=torch.float16, enabled=use_amp):
                    loss = model(input_ids=input_ids.to(device), labels=labels.to(device)).loss / args.grad_accum
                scaler.scale(loss).backward()
                loss_sum += loss.item()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            opt.zero_grad()
            sched.step()
            step += 1

            log = {"train/loss": loss_sum, "train/lr": sched.get_last_lr()[0], "train/epoch": step * args.grad_accum / len(examples)}
            if run:
                run.log(log, step=step)
            if step % 10 == 0 or step == total_steps:
                print(f"step {step}/{total_steps} loss {loss_sum:.4f} ({(time.time() - start) / 60:.1f} min)")
            if step >= total_steps:
                break

    # peak gpu memory - how close we got to the t4's 15gb
    peak_gb = round(torch.cuda.max_memory_allocated() / 1e9, 1) if device == "cuda" else None
    minutes = round((time.time() - start) / 60, 1)
    print(f"done in {minutes} min, peak gpu memory {peak_gb} gb")

    # saves only the lora matrices + adapter_config.json (which base model it goes on)
    os.makedirs(out, exist_ok=True)
    model.save_pretrained(out)
    with open(os.path.join(out, "train_config.json"), "w") as f:
        json.dump({**config, "minutes": minutes, "peak_gpu_gb": peak_gb}, f, indent=2)
    print(f"saved adapter -> {out}")
    if run:
        run.summary["minutes"] = minutes
        run.summary["peak_gpu_gb"] = peak_gb
        run.finish()


if __name__ == "__main__":
    main()
