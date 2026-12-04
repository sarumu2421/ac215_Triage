# llm_parse.py - use qwen to turn each criterion into structured json
# (types + list of separate checks), saved to the llm_criteria table
# reads criteria already loaded by load_db.py / main.py, so run one of those first
# run: uv run --group llm python llm_parse.py               -> every criterion not parsed yet
#      uv run --group llm python llm_parse.py NCT06234137   -> just that trial
# fine-tuned qwen (lora adapter from train/task.py, prompt it was trained w):
#      uv run --group llm --group train python llm_parse.py NCT06234137 \
#        --prompt prompts/prompt_v4.py --adapter train/adapters/<run>
#      -> saved as model "Qwen/Qwen2.5-1.5B-Instruct+lora_n1500", prompt_version "v4"
#      (copy the adapter down first: gcloud storage cp -r gs://ac215-triage-data/train/runs/<run>/model/* train/adapters/<run>/)
# --limit 5 -> only the first 5 criteria (try it out / time it)
import argparse
import importlib.util
import json
import os
import re
import sys
import time
from datetime import UTC, datetime

from load_db import apply_schema, get_connection

PROMPT_VERSION = "v2"  # bump whenever SYSTEM_PROMPT changes
# v2: no section in input (model confused "exclusion" w negation), every type
# defined, demographic narrowed, ranges count as thresholds, examples w no types + demographic
TYPES = {"negation", "temporal", "numeric", "demographic", "administrative"}
ITEM_KEYS = {"concept", "negated", "threshold", "time_window"}

SYSTEM_PROMPT = """you extract structured data from one clinical trial eligibility criterion.
reply with only json, no other text, in this shape:
{"types": [...], "items": [{"concept": ..., "negated": ..., "threshold": ..., "time_window": ...}]}

types - pick only the ones that apply, can be empty:
- "negation": the text itself has a negating word like no, not, without, never, except, excluding
- "temporal": the text has a time window or history, like within 4 weeks, prior to, history of
- "numeric": the text has a number cutoff or range, like >= 60%, 18-75 years, < 1.5 x ULN
- "demographic": age/age range, sex, pregnancy, breastfeeding, and/or menopausal status
- "administrative": consent, language, compliance, devices, other trial participation
judge the words of the criterion only - a criterion is not negation just because it
describes something that would exclude a patient

items: one entry per separate check in the criterion
- concept: what is being checked, short
- negated: true only if the text itself negates it ("no prior chemotherapy"), else false
- threshold: number cutoff or range as written (">= 60%", "18-75 years"), else null
- time_window: time limit as written ("within 4 weeks before enrollment"), else null

example 1:
criterion: No chemotherapy within 6 months; LVEF >= 50%
{"types": ["negation", "temporal", "numeric"], "items": [
 {"concept": "chemotherapy", "negated": true, "threshold": null, "time_window": "within 6 months"},
 {"concept": "LVEF", "negated": false, "threshold": ">= 50%", "time_window": null}]}

example 2:
criterion: Known HIV infection
{"types": [], "items": [{"concept": "HIV infection", "negated": false, "threshold": null, "time_window": null}]}

example 3:
criterion: Women aged 20-65 years
{"types": ["demographic", "numeric"], "items": [
 {"concept": "female sex", "negated": false, "threshold": null, "time_window": null},
 {"concept": "age", "negated": false, "threshold": "20-65 years", "time_window": null}]}
"""


def parse_output(raw):
    # returns the parsed dict if the model followed our format, else None
    # small models sometimes wrap json in ```json fences or add text around it -
    # so grab from the first { to the last }
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None

    # check it has the exact shape we asked for
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("types"), list) or not isinstance(data.get("items"), list):
        return None
    if not set(data["types"]) <= TYPES:  # only allowed type names
        return None
    for item in data["items"]:
        if not isinstance(item, dict) or set(item) != ITEM_KEYS:
            return None
    return data


def parse_criterion(tok, model, device, text, system=SYSTEM_PROMPT):
    # imported here (not at top) so tests + the docker image work w/o torch installed
    from try_qwen import ask

    # no section on purpose - types/negated are about the criterion's own words
    # (section is already stored in the criteria table)
    prompt = f"criterion: {text}"
    raw = ask(tok, model, device, prompt, system=system, max_new_tokens=400)
    return raw, parse_output(raw)


def parse_batch(tok, model, device, texts, system=SYSTEM_PROMPT):
    # same as parse_criterion, but a list of criteria in 1 model call (--batch-size).
    # returns [(raw, data), ...] in the same order as texts
    from try_qwen import ask_batch

    prompts = [f"criterion: {text}" for text in texts]
    raws = ask_batch(tok, model, device, prompts, system=system, max_new_tokens=400)
    return [(raw, parse_output(raw)) for raw in raws]


def by_length(criteria):
    # shortest text first. a batch is only done when its longest reply is done, so
    # similar-length criteria in the same batch = less time waiting on 1 long one
    return sorted(criteria, key=lambda c: len(c["text"]))


def chunks(items, size):
    # [a, b, c, d, e], 2 -> [a, b], [c, d], [e]
    for i in range(0, len(items), size):
        yield items[i:i + size]


def criteria_to_parse(conn, model_name, nct_id=None, version=PROMPT_VERSION):
    # criteria loaded by load_db.py that have no llm result yet for this model +
    # prompt version, or whose text changed since they were parsed (stale).
    # this is also the cache: anything already parsed w the same text is skipped
    # version = prompt version (v2 = the prompt in this file, v4 = prompts/prompt_v4.py)
    query = """
        select c.criterion_id, c.section, c.text from criteria c
        left join llm_criteria l on l.criterion_id = c.criterion_id
            and l.model = %s and l.prompt_version = %s
        where (l.criterion_id is null or l.text <> c.text)
    """
    params = [model_name, version]
    if nct_id:
        query += " and c.nct_id = %s"
        params.append(nct_id)
    return conn.execute(query + " order by c.nct_id, c.position", params).fetchall()


def save_result(conn, criterion_id, model_name, text, raw, data, version=PROMPT_VERSION):
    conn.execute(
        """
        insert into llm_criteria (criterion_id, model, prompt_version, text, types,
                                  items, raw_output, valid_json, created_at)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict (criterion_id, model, prompt_version) do update set
            text = excluded.text, types = excluded.types, items = excluded.items,
            raw_output = excluded.raw_output, valid_json = excluded.valid_json,
            created_at = excluded.created_at
        """,
        (criterion_id, model_name, version, text,
         data["types"] if data else None,
         json.dumps(data["items"]) if data else None,
         raw, data is not None, datetime.now(UTC)),
    )
    conn.commit()  # save each row right away, so a crash mid-trial keeps finished work


def load_prompt(path):
    # no --prompt -> v2, the prompt in this file. else PROMPT_VERSION + SYSTEM_PROMPT from
    # a prompts/prompt_vN.py file (same as eval/predict_qwen.py)
    if path is None:
        return PROMPT_VERSION, SYSTEM_PROMPT
    spec = importlib.util.spec_from_file_location("prompt", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PROMPT_VERSION, mod.SYSTEM_PROMPT


def adapter_n_train(adapter, version):
    # train/task.py saves train_config.json next to the adapter: which prompt it was
    # trained w + how many examples. the adapter only works right w its own prompt
    with open(os.path.join(adapter, "train_config.json")) as f:
        train_config = json.load(f)
    if train_config["prompt_version"] != version:
        sys.exit(f"adapter was trained w prompt {train_config['prompt_version']}, not {version} - pass that --prompt")
    return train_config["n_train"]


def main(argv=None):
    # the whole command-line run, in a function so tests can call it w their own args
    ap = argparse.ArgumentParser()
    ap.add_argument("nct_id", nargs="?", help="just this trial (default: all loaded trials)")
    ap.add_argument("--prompt", help="prompt file, e.g. prompts/prompt_v4.py (default: v2 in this file)")
    ap.add_argument("--adapter", help="lora adapter dir from train/task.py (default: base qwen)")
    ap.add_argument("--limit", type=int, help="only the first N criteria")
    ap.add_argument("--batch-size", type=int, default=1,
                    help="criteria per model call (default 1 = one at a time; e.g. 16 on a gpu)")
    args = ap.parse_args(argv)  # argv=None -> the command line, same as before

    from try_qwen import MODEL_NAME, load_model

    version, system_prompt = load_prompt(args.prompt)
    model_name = MODEL_NAME
    if args.adapter:
        # check the adapter before touching the db / loading anything
        model_name = f"{MODEL_NAME}+lora_n{adapter_n_train(args.adapter, version)}"

    n_valid = 0
    with get_connection() as conn:
        apply_schema(conn)
        conn.commit()  # keep the schema even if we exit early below
        todo = criteria_to_parse(conn, model_name, args.nct_id, version)[:args.limit]
        scope = args.nct_id or "all loaded trials"
        if not todo:
            # nothing new - also hit if the trial was never loaded (run load_db.py / main.py first)
            print(f"nothing to parse for {scope} (already parsed, or not loaded yet)")
            sys.exit(0)

        # only load the model (~3gb, a few seconds) once we know there's work to do
        tok, model, device = load_model()
        if args.adapter:
            from peft import PeftModel
            # lora weights on top of base qwen, then merged in -> same speed as plain qwen
            model = PeftModel.from_pretrained(model, args.adapter).merge_and_unload()
            model.eval()
        print(f"parsing {len(todo)} criteria from {scope} w {model_name} + prompt {version} "
              f"on {device}, batch size {args.batch_size}")

        if args.batch_size > 1:
            todo = by_length(todo)  # each row is saved by id, so the order doesn't matter

        start = time.time()
        n_done = 0
        for batch in chunks(todo, args.batch_size):
            results = parse_batch(tok, model, device, [c["text"] for c in batch], system_prompt)
            for c, (raw, data) in zip(batch, results):
                save_result(conn, c["criterion_id"], model_name, c["text"], raw, data, version)
                n_valid += data is not None
                print(f"\n[{c['criterion_id']}] {c['text'][:100]}")
                print(f"  -> {json.dumps(data) if data else 'INVALID: ' + raw[:200]}")
            n_done += len(batch)
            # progress + speed so far, so a long cloud run shows how far along it is
            secs = time.time() - start
            print(f"--- {n_done}/{len(todo)} done, {secs / n_done:.2f} s per criterion so far")

    secs = time.time() - start
    print(f"\nparsed {len(todo)}, valid json {n_valid}/{len(todo)}, batch size {args.batch_size}, "
          f"{secs / 60:.1f} min ({secs / len(todo):.2f} s per criterion)")


if __name__ == "__main__":
    main()
