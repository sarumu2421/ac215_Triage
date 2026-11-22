# gemini_label.py - gemini tags criteria w the v4 prompt (silver labels for training data)
# step 1: run on the dev 50 once, compare to our hand labels = how good gemini's labels are
#   (= roughly the ceiling for the fine-tuned qwen, since it learns from these labels)
# step 2: run on 1000-2000 snapshot criteria (none from the 150 eval trials) = train set
# test 100: ok to score gemini on it (v4 is frozen + gemini's test labels never go into training).
#   never change the prompt or training data because of test scores
#
# input: any csv w criterion_id + text columns (label columns optional - if there, prints agreement)
# output: csv w criterion_id, text, the 5 type columns (0/1), model, prompt_version, raw json.
#   has criterion_id + the 5 type columns, so score_qwen.py can score it like the qwen predictions.
#   saves each row as it goes + skips rows already done (same model + prompt), so reruns resume
#
# run (from src/ingester, needs gcp login - see bottom):
#   dev check: uv run python train/gemini_label.py ../../data/eval/criterion_labels.csv eval/predictions/gemini_v4.csv
#   add --limit 3 to try 3 rows first
#   score:     uv run python eval/score_qwen.py eval/predictions/gemini_v4.csv  (dev only - test is skipped)
import csv
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel

HERE = os.path.dirname(os.path.abspath(__file__))
# prompt v4 from the repo (the agreed label rules) - same prompt qwen is scored w
sys.path.insert(0, os.path.join(HERE, "..", "prompts"))
from prompt_v4 import PROMPT_VERSION, SYSTEM_PROMPT

# same model + settings as the matching api (src/api/matching_api.py)
LABEL_MODEL = os.environ.get("LABEL_MODEL", "gemini-3.8-flash")
VERTEX_LOCATION = os.environ.get("VERTEX_LOCATION", "global")
MAX_PARALLEL = 5  # vertex's shared quota answers 429 to big bursts
RETRY = types.HttpRetryOptions(attempts=6, initial_delay=2, max_delay=30, http_status_codes=[429, 503])

LABEL_COLS = ["negation", "temporal", "numeric", "demographic", "administrative"]
OUT_COLS = ["criterion_id", "text"] + LABEL_COLS + ["model", "prompt_version", "raw"]

TypeName = Literal["negation", "temporal", "numeric", "demographic", "administrative"]


# same json shape the prompt asks for (+ qwen's parse_output checks), so gemini can't drift from it
class Item(BaseModel):
    concept: str
    negated: bool
    threshold: str | None
    time_window: str | None


class Parsed(BaseModel):
    types: list[TypeName]
    items: list[Item]


def label_one(client, text):
    response = client.models.generate_content(
        model=LABEL_MODEL,
        contents=f"criterion: {text}",  # same input format as qwen (llm_parse.py)
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0, response_mime_type="application/json", response_schema=Parsed,
            thinking_config=types.ThinkingConfig(thinking_level="low"),
            http_options=types.HttpOptions(retry_options=RETRY),
        ),
    )
    if response.parsed is None:
        raise RuntimeError(f"no valid json: {(response.text or '')[:200]}")
    return response.parsed


def already_done(out_path):
    # rows labeled earlier w this same model + prompt -> skip them
    if not os.path.exists(out_path):
        return set()
    with open(out_path) as f:
        return {r["criterion_id"] for r in csv.DictReader(f)
                if r["model"] == LABEL_MODEL and r["prompt_version"] == PROMPT_VERSION}


def agreement(rows, out_path):
    # quick check vs hand labels, per type (not the real scoring script - that's srinidhi's)
    with open(out_path) as f:
        gem = {r["criterion_id"]: r for r in csv.DictReader(f)}
    both = [(r, gem[r["criterion_id"]]) for r in rows if r["criterion_id"] in gem]
    print(f"\ngemini vs hand labels on {len(both)} criteria")
    print(f"{'type':<15}{'tp':>4}{'fp':>4}{'fn':>4}{'prec':>7}{'rec':>7}")
    for col in LABEL_COLS:
        tp = sum(h[col] == "1" and g[col] == "1" for h, g in both)
        fp = sum(h[col] != "1" and g[col] == "1" for h, g in both)
        fn = sum(h[col] == "1" and g[col] != "1" for h, g in both)
        prec = f"{tp / (tp + fp):.2f}" if tp + fp else "-"
        rec = f"{tp / (tp + fn):.2f}" if tp + fn else "-"
        print(f"{col:<15}{tp:>4}{fp:>4}{fn:>4}{prec:>7}{rec:>7}")
    # the disagreements are the useful part - read these to see if gemini or we are wrong
    print("\ndisagreements:")
    for h, g in both:
        diff = [f"{c}: hand {h[c] or 0} gemini {g[c]}" for c in LABEL_COLS if (h[c] == "1") != (g[c] == "1")]
        if diff:
            print(f"  [{h['criterion_id']}] {h['text'][:90]}\n    " + "; ".join(diff))


if __name__ == "__main__":
    argv = sys.argv[1:]
    limit = None
    if "--limit" in argv:
        i = argv.index("--limit")
        limit = int(argv[i + 1])
        del argv[i:i + 2]  # drop "--limit N" so N isn't read as a file name
    if len(argv) != 2:
        sys.exit("usage: gemini_label.py <in.csv> <out.csv> [--limit N]")
    in_path, out_path = argv

    with open(in_path) as f:
        rows = list(csv.DictReader(f))
    done = already_done(out_path)
    todo = [r for r in rows if r["criterion_id"] not in done][:limit]
    print(f"{len(rows)} criteria in {in_path}, {len(done)} already done, labeling {len(todo)} "
          f"w {LABEL_MODEL} + prompt {PROMPT_VERSION}")

    client = genai.Client(vertexai=True, project=os.environ.get("GCP_PROJECT"), location=VERTEX_LOCATION)
    new_file = not os.path.exists(out_path)
    with open(out_path, "a", newline="") as f, ThreadPoolExecutor(MAX_PARALLEL) as pool:
        w = csv.DictWriter(f, fieldnames=OUT_COLS)
        if new_file:
            w.writeheader()
        # pool.map keeps input order; one failed row is reported + skipped, the rest keep going
        def safe(r):
            try:
                return r, label_one(client, r["text"]), None
            except Exception as e:  # noqa: BLE001 - any error = skip this row, keep going
                return r, None, e
        n_failed = 0
        for r, parsed, err in pool.map(safe, todo):
            if err:
                n_failed += 1
                print(f"[{r['criterion_id']}] FAILED: {err}")
                continue
            w.writerow({"criterion_id": r["criterion_id"], "text": r["text"],
                        **{c: int(c in parsed.types) for c in LABEL_COLS},
                        "model": LABEL_MODEL, "prompt_version": PROMPT_VERSION,
                        "raw": json.dumps(parsed.model_dump())})
            f.flush()  # save each row right away, so a crash keeps finished work
            print(f"[{r['criterion_id']}] {r['text'][:70]} -> {parsed.types}")
    print(f"\nlabeled {len(todo) - n_failed}, failed {n_failed} -> {out_path}")

    if all(c in rows[0] for c in LABEL_COLS):
        agreement(rows, out_path)
