# try_match.py - run trial matching for one patient in the terminal and print every step.
# same code as POST /patients/match, but w progress logs and a readable report
# needs cloud sql on + the proxy running, then from ac215_Triage/:
#   docker compose up -d cloud-postgres
#   docker compose run --rm --no-deps api python try_match.py P001            -> patient from the patients table
#   docker compose run --rm --no-deps api python try_match.py my_patient.json -> patient json file (path inside src/api)
# options:
#   --retrieval-only   stop after the vector search (fast, ~1s, one embedding call)
#   --k 30             how many criteria to retrieve
#   --save out.json    also write the full api response to a file (inside src/api)
import argparse
import json
import logging
import textwrap

from matching_api import match
from retrieval_api import DEFAULT_K, retrieve
from trials_api import get_connection

WIDTH = 100


def wrap(text, indent="    "):
    return textwrap.fill(text or "", WIDTH, initial_indent=indent, subsequent_indent=indent)


def heading(title):
    print(f"\n{'=' * WIDTH}\n{title}\n{'=' * WIDTH}")


def load_patient(arg):
    if arg.endswith(".json"):
        with open(arg) as f:
            return json.load(f)
    with get_connection() as conn:
        row = conn.execute("select record from patients where patient_id = %s", (arg,)).fetchone()
    if row is None:
        raise SystemExit(f"patient {arg} not found in the patients table")
    return row["record"]


def print_retrieval(retrieval):
    heading("STEP 1 - RETRIEVAL: patient text that was embedded")
    print(wrap(retrieval["query_text"]))
    heading(f"top {len(retrieval['criteria'])} inclusion criteria (cosine similarity)")
    for c in retrieval["criteria"]:
        print(f"{c['rank']:>3}  {c['similarity']:.3f}  {c['nct_id']}  {c['text'][:70]}")


def print_match(r):
    print_retrieval(r["retrieval"])

    heading("STEPS 2-4 - CANDIDATE TRIALS (semantic score + gemini inclusion check), final ranking")
    print(f"{'rank':<5}{'trial':<13}{'semantic':>9}{'retr':>7}  {'met/not/unk':<12}{'tier':<17}title")
    for t in r["trials"]:
        s, l = t["semantic"], t["llm"]
        print(f"{t['rank']:<5}{t['nct_id']:<13}{s['score']:>9.3f}{s['n_retrieved']:>3}/{s['n_inclusion']:<3}  "
              f"{l['n_met']}/{l['n_not_met']}/{l['n_unknown']:<8}{l['tier']:<17}{t['brief_title'][:40]}")
        if t["summary"]:
            print(wrap(t["summary"], "       "))

    pick = r["inclusion_pick"]
    heading(f"STEP 4 - BEST PICK from inclusion criteria: {pick['nct_id']}")
    print(wrap(pick["reasoning"]))
    picked = next(t for t in r["trials"] if t["nct_id"] == pick["nct_id"])
    print("\n  inclusion verdicts (R = retrieved by the vector search):")
    for c in picked["criteria"]:
        print(f"    {c['verdict']:<8} {'R' if c['retrieved'] else ' '} {c['text'][:60]}")
        print(wrap(c["reason"], "               -> "))

    m = r["match"]
    heading("STEP 5 - CONFIRMATION w exclusion criteria. tried: "
            + ", ".join(f"{t['nct_id']}={t['decision']}" for t in m["tried"]))
    for c in m["exclusion_criteria"]:
        print(f"    {c['verdict']:<15} {c['text'][:70]}")
        print(wrap(c["reason"], "                    -> "))
    if m["decision"] == "no_match":
        for rej in m["tried"]:
            print(f"\n  rejected {rej['nct_id']}:")
            print(wrap(rej["clinical_reasoning"]))

    heading(f"RESULT: {m['nct_id'] or 'no match'} - {m['decision'].upper()}"
            + (f"\n{m['brief_title']}" if m["brief_title"] else ""))
    print("\n  for the coordinator:")
    print(wrap(m["clinical_reasoning"]))
    print("\n  for the patient:")
    print(wrap(m["patient_explanation"]))
    print(f"\n  timings (s): {r['timings_s']}  total {sum(r['timings_s'].values()):.1f}s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="run trial matching for one patient")
    parser.add_argument("patient", help="patient_id in the patients table (e.g. P001), or a .json file")
    parser.add_argument("--k", type=int, default=DEFAULT_K)
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--save", help="write the full response json to this file")
    args = parser.parse_args()

    # progress logs from matching_api while it runs
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("google_genai").setLevel(logging.WARNING)  # "AFC is enabled..." on every call

    patient = load_patient(args.patient)
    if args.retrieval_only:
        result = retrieve(patient, args.k)
        print_retrieval(result)
    else:
        result = match(patient, args.k)
        print_match(result)

    if args.save:
        with open(args.save, "w") as f:
            json.dump(result, f, indent=2, default=str)
        print(f"\nfull response saved to {args.save}")
