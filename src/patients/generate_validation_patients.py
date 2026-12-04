# generate_validation_patients.py - build a reference validation set for the matcher:
# synthetic patients made to match specific trials, so we know the right answer
#   1. pick N_TRIALS drug trials (phase 1-4) from the database (fixed seed; only trials w
#      embedded inclusion criteria, since the matcher can't retrieve the others)
#   2. gemini plans N_PATIENTS patients: each gets 1-3 target trials it should match
#      (N_NO_MATCH patients get none)
#   3. gemini writes each patient (same fields as chatgpt_patients.json), meeting every
#      criterion of its targets and clearly failing every other trial in the pool
#   4. a separate gemini call checks each patient against all trials in the pool; a patient
#      whose result doesn't match its targets is regenerated (up to MAX_ATTEMPTS)
#   5. writes the patients + answer key, then loads the patients into the patients table
# progress (trial pool, plan, finished patients) is saved to validation_progress.json as it
# goes - after a crash (e.g. vertex 429s), the same command picks up where it stopped
# outputs (in this folder):
#   validation_patients.json  - the patients only, same format as chatgpt_patients.json
#                               (re-load any time: python load_patients.py validation_patients.json)
#   validation_matches.txt    - the answer key: patient_id -> trials it should match
#   validation_reasons.json   - why each patient matches / doesn't match each trial, + the check
# the answer key is kept out of the patient records on purpose: the matcher is given the whole
# record, so a target list inside it would leak the answer
# run: python generate_validation_patients.py           -> refuses to overwrite an existing set
#      python generate_validation_patients.py --force   -> start over (a new, different set)
#      python generate_validation_patients.py --no-load -> write the files, skip the database
import argparse
import functools
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from google import genai
from google.genai import errors, types
from load_patients import apply_schema, get_connection, load_patient

N_TRIALS = 30
N_PATIENTS = 50
N_NO_MATCH = 1  # patients that match none of the trials
MAX_TARGETS = 3  # every other patient matches 1 to MAX_TARGETS trials
SEED = 215  # same seed + same database -> same trial pool
ID_PREFIX = "V"  # V001-V050, so they don't collide w the synthetic P001-P100
EMBED_MODEL = "gemini-embedding-2"  # must match ingester/embed_criteria.py
# drug trials only (trials.phase). observational / device studies (phase null or NA) - tumor
# banks, genetic testing, imaging - accept almost any patient or check things the record
# doesn't have (ethnicity, archived tissue), so a patient can't be made to clearly fail them
PHASES = ["EARLY_PHASE1", "PHASE1", "PHASE2", "PHASE3", "PHASE4"]
MODEL = os.environ.get("GEN_MODEL", "gemini-3.8-flash")
LOCATION = os.environ.get("VERTEX_LOCATION", "global")
MAX_ATTEMPTS = 3  # per patient: generate -> check, regenerate if the check disagrees
# patients generated at once. each call sends the whole trial pool (~30k tokens), so vertex's
# shared quota runs out fast - more than 2 got 429s that outlasted every retry
MAX_PARALLEL = 2
RETRY = types.HttpRetryOptions(attempts=8, initial_delay=2, max_delay=60, http_status_codes=[429, 503])
RATE_LIMIT_WAITS = 5  # after the sdk's own retries give up on a 429: wait + try again this often
RATE_LIMIT_WAIT_S = 90

HERE = os.path.dirname(os.path.abspath(__file__))
PATIENTS_FILE = os.path.join(HERE, "validation_patients.json")
MATCHES_FILE = os.path.join(HERE, "validation_matches.txt")
REASONS_FILE = os.path.join(HERE, "validation_reasons.json")
PROGRESS_FILE = os.path.join(HERE, "validation_progress.json")  # deleted once the set is done


# ---------- 1. trial pool ----------

def fetch_trials(conn, n=N_TRIALS, seed=SEED):
    # md5(nct_id || seed) = a random order that stays the same between runs
    trials = conn.execute(
        """
        select t.nct_id, t.brief_title, t.conditions from trials t
        where t.phase && %(phases)s::text[]
          and exists (
            select 1 from criteria c
            join criterion_embeddings e on e.criterion_id = c.criterion_id
                and e.model = %(model)s and e.text = c.text
            where c.nct_id = t.nct_id and c.section = 'inclusion')
        order by md5(t.nct_id || %(seed)s)
        limit %(n)s
        """,
        {"model": EMBED_MODEL, "phases": PHASES, "seed": str(seed), "n": n},
    ).fetchall()
    criteria = conn.execute(
        "select nct_id, section, text from criteria where nct_id = any(%s) order by nct_id, position",
        ([t["nct_id"] for t in trials],),
    ).fetchall()
    by_id = {t["nct_id"]: {**t, "criteria": []} for t in trials}
    for c in criteria:
        by_id[c["nct_id"]]["criteria"].append(c)
    return sorted(by_id.values(), key=lambda t: t["nct_id"])


def trial_text(trial):
    # one trial, as the model sees it: title, conditions, then criteria by section
    lines = [f"TRIAL {trial['nct_id']}: {trial['brief_title']}"]
    if trial.get("conditions"):
        lines.append(f"conditions: {', '.join(trial['conditions'])}")
    for section in ("inclusion", "exclusion", "unspecified"):
        texts = [c["text"] for c in trial["criteria"] if c["section"] == section]
        if texts:
            lines.append(f"{section.upper()} CRITERIA:")
            lines += [f"- {t}" for t in texts]
    return "\n".join(lines)


def pool_text(trials):
    return "\n\n".join(trial_text(t) for t in trials)


# ---------- gemini ----------

@functools.cache
def get_client():
    # vertex ai, logged in w the service account key in GOOGLE_APPLICATION_CREDENTIALS
    return genai.Client(vertexai=True, project=os.environ.get("GCP_PROJECT"), location=LOCATION)


def generate_json(prompt, temperature):
    for wait in range(RATE_LIMIT_WAITS + 1):
        try:
            response = get_client().models.generate_content(
                model=MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=temperature, response_mime_type="application/json",
                    http_options=types.HttpOptions(retry_options=RETRY),
                ),
            )
            break
        except errors.ClientError as e:
            if e.code != 429 or wait == RATE_LIMIT_WAITS:
                raise
            print(f"rate limited (429), waiting {RATE_LIMIT_WAIT_S}s")
            time.sleep(RATE_LIMIT_WAIT_S)
    try:
        return json.loads(response.text)
    except (TypeError, json.JSONDecodeError):
        raise RuntimeError(f"{MODEL} returned no valid json: {(response.text or '')[:200]}")


# ---------- 2. plan: which trials each patient should match ----------

PLAN_PROMPT = """I'm building a validation set for a breast cancer clinical trial matching tool.
Below are {n_trials} trials with their eligibility criteria. Plan {n_patients} fully synthetic
(fictional) patients:
- exactly {n_no_match} patient(s) must match NONE of the trials (e.g. fails a key inclusion
  criterion of every trial, or has an exclusion that most of them share)
- every other patient matches between 1 and {max_targets} of the trials: meets every inclusion
  criterion and none of the exclusion criteria of each of them
- trials matched together must be compatible (same subtype, stage, prior-therapy needs)
- a patient must clearly NOT match any trial outside its list
- use every trial at least once if you can, and spread the patients across trials
- vary the patients: subtype (HR+/HER2-, HER2+, triple-negative), early vs metastatic, number
  of prior treatment lines, age, and edge cases that decide eligibility (brain metastases,
  ECOG 2-3, labs near cutoffs, recent treatment, other cancers, pregnancy) - but only where
  they keep the patient eligible for its own targets

Return json: {{"patients": [{{"targets": ["NCT..."], "sketch": "2-3 sentences: subtype, stage,
treatment history, and what keeps the patient out of the other trials"}}]}}
with exactly {n_patients} entries. Use the nct ids exactly as given.

{trials}"""


def validate_plan(plan, nct_ids):
    # model output -> list of {patient_id, targets, sketch}, or ValueError if it doesn't
    # follow the rules. ids are given here, in order, not by the model
    entries = plan.get("patients") if isinstance(plan, dict) else None
    if not isinstance(entries, list) or len(entries) != N_PATIENTS:
        raise ValueError(f"expected {N_PATIENTS} patients, got {len(entries) if isinstance(entries, list) else entries!r}")
    out = []
    for i, e in enumerate(entries, 1):
        targets = list(dict.fromkeys(e.get("targets") or []))  # dedupe, keep order
        unknown = [t for t in targets if t not in nct_ids]
        if unknown:
            raise ValueError(f"patient {i}: unknown trials {unknown}")
        if len(targets) > MAX_TARGETS:
            raise ValueError(f"patient {i}: {len(targets)} targets, max is {MAX_TARGETS}")
        out.append({"patient_id": f"{ID_PREFIX}{i:03d}", "targets": targets, "sketch": e.get("sketch", "")})
    n_none = sum(not p["targets"] for p in out)
    if n_none != N_NO_MATCH:
        raise ValueError(f"expected {N_NO_MATCH} patient(s) w no match, got {n_none}")
    return out


def plan_patients(trials):
    nct_ids = {t["nct_id"] for t in trials}
    prompt = PLAN_PROMPT.format(n_trials=len(trials), n_patients=N_PATIENTS, n_no_match=N_NO_MATCH,
                                max_targets=MAX_TARGETS, trials=pool_text(trials))
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            plan = validate_plan(generate_json(prompt, temperature=0.7), nct_ids)
            break
        except ValueError as e:
            print(f"plan attempt {attempt}: {e}")
            if attempt == MAX_ATTEMPTS:
                raise
    unused = sorted(nct_ids - {t for p in plan for t in p["targets"]})
    if unused:
        print(f"note: {len(unused)} trial(s) not targeted by any patient: {', '.join(unused)}")
    return plan


# ---------- 3. write each patient ----------

# field list from chatgpt_patients_prompt.md (used for P001-P100), written out as the exact
# json keys load_patients.py, the api and the frontend read
PATIENT_PROMPT = """I'm building a clinical trial matching tool for breast cancer and need a fully
synthetic (fictional) patient to test it. Write ONE patient, id {patient_id}.

The patient must MATCH exactly these trials: {targets}
- meet every inclusion criterion and none of the exclusion criteria of each of them. Put
  every value those criteria check (labs, ECOG, prior treatments and dates, biomarkers,
  LVEF, ...) explicitly in the record - don't leave anything a target trial checks unknown
- clearly NOT match any other trial below: for each one, fail at least one inclusion
  criterion or meet at least one exclusion criterion, in a way the record states explicitly
{no_match_note}
Plan: {sketch}
{feedback}
Fields (same json keys as below):
- patient_id, age, sex
- diagnosis_date (YYYY-MM-DD, between 2018 and 2026)
- histology (e.g., invasive ductal carcinoma, invasive lobular carcinoma)
- stage (I-IV, e.g. "IIA", "IV") and TNM
- ER, PR as status + percent ("positive (90%)", "negative (<1%)"), HER2 as positive / low /
  negative, Ki-67_percent
- germline_BRCA1_2_status: "negative" / "not tested" / "positive (BRCA1)" / "positive (BRCA2)"
- metastatic_sites: list of {{"site", "details"}}, empty if none
- brain_CNS_metastases: {{"present", "treated", "stable"}} (true/false; treated/stable null if none)
- menopausal_status
- ECOG_performance_status (0-4)
- treatment_history: list of {{"drug_or_procedure", "setting" (neoadjuvant/adjuvant/metastatic),
  "line" (number or null), "start_date", "end_date" (null if ongoing),
  "reason_stopped" (completed/progression/toxicity, null if ongoing)}}
- surgeries: list of {{"procedure", "date"}}; radiation: list of {{"site", "start_date", "end_date", "purpose"}}
- recent_labs (dated within the last 30 days): {{"date", "ANC_x10_9_per_L", "platelets_x10_9_per_L",
  "hemoglobin_g_per_dL", "creatinine_mg_per_dL", "creatinine_clearance_mL_per_min",
  "total_bilirubin_mg_per_dL", "AST_U_per_L", "ALT_U_per_L"}}
- LVEF_percent (null if not measured; measure it if a target trial checks it)
- comorbidities: list of strings (e.g., diabetes, heart failure, hepatitis B/C, HIV, prior other
  cancer with year). tumor mutations or markers a trial selects on go here too, e.g.
  "PIK3CA-mutated tumor", "PD-L1 CPS 15"
- current_medications: list of strings
- pregnancy_contraception_status (if premenopausal, else "not applicable")
- missing_fields: [] (fill every field - this set tests matching, not missing information)
- one_line_summary

Keep the patient clinically consistent (dates in logical order, treatments that match the
subtype and stage, plausible lab values). Today's date is {today}.

Return json: {{"patient": {{...the patient...}},
 "match_reasons": {{"<target nct id>": "one sentence: why the patient qualifies"}},
 "non_match_reasons": {{"<every other nct id>": "one sentence: the criterion that rules them out"}}}}

TRIALS:
{trials}"""

CHECK_PROMPT = """You check one patient against each of the clinical trials below.
For EACH trial, decide from the patient record only (don't invent facts):
- "eligible": meets every inclusion criterion and none of the exclusion criteria
- "not_eligible": fails an inclusion criterion or meets an exclusion criterion
- "uncertain": the record doesn't have the information to decide
Today's date is {today}.
Return json: {{"<nct id>": {{"verdict": "...", "reason": "one sentence"}}, ...}} with every trial.

PATIENT RECORD (json):
{patient}

TRIALS:
{trials}"""


def check_mismatches(targets, nct_ids, verdicts):
    # trials where the check disagrees w the plan: a target that isn't "eligible", or an
    # other trial that isn't "not_eligible" (uncertain counts as a mismatch both ways)
    out = {}
    for nct_id in sorted(nct_ids):
        verdict = (verdicts.get(nct_id) or {}).get("verdict", "missing")
        expected = "eligible" if nct_id in targets else "not_eligible"
        if verdict != expected:
            out[nct_id] = {"expected": expected, "got": verdict,
                           "reason": (verdicts.get(nct_id) or {}).get("reason", "")}
    return out


def build_patient(item, trials):
    # generate -> check, regenerate w the check's feedback until they agree
    nct_ids = {t["nct_id"] for t in trials}
    pool, today = pool_text(trials), date.today().isoformat()
    feedback = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        out = generate_json(PATIENT_PROMPT.format(
            patient_id=item["patient_id"], targets=", ".join(item["targets"]) or "NONE",
            no_match_note="- this patient must match NONE of the trials\n" if not item["targets"] else "",
            sketch=item["sketch"], feedback=feedback, today=today, trials=pool,
        ), temperature=0.7)
        patient = out.get("patient") or {}
        patient["patient_id"] = item["patient_id"]  # keep our id even if the model changed it
        verdicts = generate_json(CHECK_PROMPT.format(
            today=today, patient=json.dumps(patient, ensure_ascii=False), trials=pool), temperature=0)
        mismatches = check_mismatches(set(item["targets"]), nct_ids, verdicts)
        status = "ok" if not mismatches else f"{len(mismatches)} mismatch(es): " + ", ".join(
            f"{n} (expected {m['expected']}, got {m['got']})" for n, m in mismatches.items())
        print(f"{item['patient_id']} attempt {attempt}: {status}")
        if not mismatches:
            break
        feedback = ("\nAn earlier version didn't work - an independent check disagreed on these "
                    "trials. Fix them:\n" + "\n".join(
                        f"- {n}: should be {m['expected']}, check said {m['got']}: {m['reason']}"
                        for n, m in mismatches.items()) + "\n")
    return {
        "patient": patient,
        "targets": item["targets"],
        "verified": not mismatches,
        "attempts": attempt,
        "sketch": item["sketch"],
        "match_reasons": out.get("match_reasons", {}),
        "non_match_reasons": out.get("non_match_reasons", {}),
        "check": verdicts,
        "mismatches": mismatches,
    }


# ---------- 5. outputs ----------

def matches_text(results, trials):
    lines = [
        (f"# validation set: synthetic patients {results[0]['patient']['patient_id']}-"
         f"{results[-1]['patient']['patient_id']} and the trials each one should match"),
        f"# generated {date.today().isoformat()} w {MODEL}, from {len(trials)} trials (seed {SEED})",
        f"# trial pool: {', '.join(t['nct_id'] for t in trials)}",
        "# patients were built to match ONLY within this pool - the database may hold other trials",
        ("# verified = an independent gemini check agreed w these matches (no = still disagreed after "
         f"{MAX_ATTEMPTS} tries; see validation_reasons.json)"),
        ("# columns (tab-separated): patient_id, matching nct ids (comma-separated, none = no match), "
         "verified, one_line_summary"),
    ]
    for r in results:
        p = r["patient"]
        lines.append("\t".join([p["patient_id"], ",".join(r["targets"]) or "none",
                                "yes" if r["verified"] else "no", p.get("one_line_summary") or ""]))
    return "\n".join(lines) + "\n"


def write_outputs(results, trials):
    with open(PATIENTS_FILE, "w") as f:
        json.dump([r["patient"] for r in results], f, indent=2, ensure_ascii=False)
    with open(MATCHES_FILE, "w") as f:
        f.write(matches_text(results, trials))
    reasons = {r["patient"]["patient_id"]: {k: v for k, v in r.items() if k != "patient"} for r in results}
    with open(REASONS_FILE, "w") as f:
        json.dump({"model": MODEL, "seed": SEED, "trial_pool": [t["nct_id"] for t in trials],
                   "patients": reasons}, f, indent=2, ensure_ascii=False)


# ---------- progress: resume after a crash ----------

progress_lock = threading.Lock()  # patients finish on different threads


def load_progress():
    if not os.path.exists(PROGRESS_FILE):
        return None
    with open(PROGRESS_FILE) as f:
        return json.load(f)


def save_progress(progress, patient_id=None, result=None):
    # add a finished patient (if given) + write the file, both under the lock - another
    # thread adding its patient mid-dump would break json.dump
    with progress_lock:
        if patient_id:
            progress["results"][patient_id] = result
        tmp = PROGRESS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(progress, f, indent=2, ensure_ascii=False)
        os.replace(tmp, PROGRESS_FILE)  # all at once, so a crash mid-write can't corrupt it


def main(force=False, load=True):
    if force:
        for path in (PROGRESS_FILE, MATCHES_FILE):
            if os.path.exists(path):
                os.remove(path)
    if os.path.exists(MATCHES_FILE):
        sys.exit(f"{MATCHES_FILE} already exists - a new run makes a different set. "
                 "use --force to regenerate, or load_patients.py validation_patients.json to re-load")

    with get_connection() as conn:
        trials = fetch_trials(conn)
    if len(trials) < N_TRIALS:
        sys.exit(f"only {len(trials)} drug trials have embedded inclusion criteria, need {N_TRIALS} "
                 "(run the ingester + embedder first)")
    print(f"trial pool: {len(trials)} trials, {sum(len(t['criteria']) for t in trials)} criteria")

    progress = load_progress()
    pool_ids = [t["nct_id"] for t in trials]
    if progress and progress["trial_pool"] != pool_ids:
        sys.exit(f"{PROGRESS_FILE} was made from a different trial pool (the database changed?). "
                 "use --force to start over")
    if progress:
        print(f"resuming: {len(progress['results'])}/{len(progress['plan'])} patients already done")
    else:
        progress = {"model": MODEL, "seed": SEED, "trial_pool": pool_ids,
                    "plan": plan_patients(trials), "results": {}}
        save_progress(progress)
    plan, done = progress["plan"], progress["results"]

    def build_and_save(item):
        result = build_patient(item, trials)
        save_progress(progress, item["patient_id"], result)
        return result

    todo = [item for item in plan if item["patient_id"] not in done]
    print(f"planned {len(plan)} patients, generating {len(todo)} w {MODEL} ({MAX_PARALLEL} at a time)...")
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
        list(pool.map(build_and_save, todo))
    results = [done[item["patient_id"]] for item in plan]

    write_outputs(results, trials)
    os.remove(PROGRESS_FILE)
    n_bad = sum(not r["verified"] for r in results)
    print(f"wrote {PATIENTS_FILE}, {MATCHES_FILE}, {REASONS_FILE}")
    print(f"{len(results) - n_bad}/{len(results)} patients verified" +
          (f" - check the {n_bad} marked 'no' in {os.path.basename(MATCHES_FILE)}" if n_bad else ""))

    if load:
        with get_connection() as conn:  # one transaction: every patient loads or none do
            apply_schema(conn)
            for r in results:
                load_patient(conn, r["patient"], source=os.path.basename(PATIENTS_FILE))
        print(f"loaded {len(results)} patients into the patients table")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="overwrite an existing validation set")
    parser.add_argument("--no-load", action="store_true", help="write the files, don't load the database")
    args = parser.parse_args()
    main(force=args.force, load=not args.no_load)
