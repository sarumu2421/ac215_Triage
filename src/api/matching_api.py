import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Literal

from fastapi import APIRouter, Body, HTTPException
from google.genai import errors, types
from pydantic import BaseModel

from retrieval_api import DEFAULT_K, get_genai_client, retrieve
from trials_api import get_connection

router = APIRouter()
# step-by-step progress; shows in `docker compose logs api` and in try_match.py
log = logging.getLogger("triage.matching")

# patient -> best matching trial, in 5 steps:
#   1. retrieve: top-k inclusion criteria by embedding similarity (retrieval_api.py)
#   2. semantic score per trial, from the retrieved criteria (no model calls)
#   3. gemini judges every inclusion criterion of each candidate trial: met / not_met / unknown
#   4. gemini picks the best trial from steps 2 + 3, w reasoning
#   5. gemini confirms that pick against ALL its criteria (adds exclusion) and writes the
#      explanation for the patient. rejected -> next trial in the ranking
MATCH_MODEL = os.environ.get("MATCH_MODEL", "gemini-3.8-flash")
MAX_CANDIDATES = 10  # at most this many trials (best semantic scores) go to the gemini check
MAX_CONFIRM_TRIES = 3  # step 5 tries at most this many trials (in ranking order)
# gemini 3.x "thinks" before answering - more thinking is slower. env var so it can be tuned
THINKING_LEVEL = os.environ.get("MATCH_THINKING_LEVEL", "low")
MAX_PARALLEL = 5  # step 3 calls at once - vertex's shared quota answers 429 to big bursts
# vertex returns 429 when shared capacity is busy -> retry w growing waits (2s, 4s, 8s, ...)
RETRY = types.HttpRetryOptions(attempts=6, initial_delay=2, max_delay=30, http_status_codes=[429, 503])

# tier names match trials.eligibility_tier in ingester/schema.sql
TIER_ORDER = {"likely_eligible": 0, "needs_review": 1, "likely_excluded": 2}


# ---------- step 2: semantic score ----------

def semantic_scores(retrieved, n_inclusion):
    # retrieved = retrieval criteria rows; n_inclusion = {nct_id: total inclusion criteria}.
    # score = sum of the trial's retrieved similarities / its total inclusion criteria
    # (= coverage x mean similarity): high when many of the trial's criteria match the
    # patient strongly, so a trial isn't ranked high from one lucky criterion
    by_trial = {}
    for c in retrieved:
        by_trial.setdefault(c["nct_id"], []).append(c["similarity"])
    scores = {}
    for nct_id, sims in by_trial.items():
        total = max(n_inclusion.get(nct_id, len(sims)), len(sims))
        scores[nct_id] = {
            "score": round(sum(sims) / total, 4),
            "n_retrieved": len(sims),
            "n_inclusion": total,
            "coverage": round(len(sims) / total, 4),
            "mean_similarity": round(sum(sims) / len(sims), 4),
            "max_similarity": round(max(sims), 4),
        }
    return scores


# ---------- step 3: gemini criterion check ----------

class CriterionVerdict(BaseModel):
    criterion_id: str
    verdict: Literal["met", "not_met", "unknown"]
    reason: str


class TrialJudgement(BaseModel):
    verdicts: list[CriterionVerdict]


JUDGE_PROMPT = """You check one patient against one clinical trial's inclusion criteria.
For EACH criterion below, decide:
- "met": the patient record shows the criterion is satisfied
- "not_met": the patient record shows it is not satisfied
- "unknown": the record doesn't have the information needed. null or missing fields mean
  unknown - never assume a missing value passes. also use "unknown" for text that isn't a
  checkable condition (a heading, or a study-population description)
Judge only from the patient record; don't invent facts. A criterion with several parts is
"met" only if every part is met. Today's date is {today} (for time windows).
reason: one short sentence naming the patient values you used.
Return one verdict per criterion, using its criterion_id exactly as given.

PATIENT RECORD (json):
{patient}

TRIAL {nct_id}: {title}
INCLUSION CRITERIA:
{criteria}"""


def generate_json(prompt, schema):
    # structured output: gemini must reply w json matching the pydantic schema.
    # temperature 0 -> same input gives (nearly) the same answer
    response = get_genai_client().models.generate_content(
        model=MATCH_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0, response_mime_type="application/json", response_schema=schema,
            thinking_config=types.ThinkingConfig(thinking_level=THINKING_LEVEL),
            http_options=types.HttpOptions(retry_options=RETRY),
        ),
    )
    if response.parsed is None:
        raise RuntimeError(f"{MATCH_MODEL} returned no valid json: {(response.text or '')[:200]}")
    return response.parsed


def judge_trial(patient, trial, criteria):
    prompt = JUDGE_PROMPT.format(
        today=date.today().isoformat(),
        patient=json.dumps(patient, ensure_ascii=False),
        nct_id=trial["nct_id"],
        title=trial["brief_title"],
        criteria="\n".join(f"[{c['criterion_id']}] {c['text']}" for c in criteria),
    )
    t0 = time.monotonic()
    verdicts = generate_json(prompt, TrialJudgement).verdicts
    counts = {k: sum(v.verdict == k for v in verdicts) for k in ("met", "not_met", "unknown")}
    log.info("  [3] %s: %d criteria judged in %.1fs -> %s", trial["nct_id"], len(verdicts),
             time.monotonic() - t0, counts)
    return verdicts


def summarize_verdicts(criteria, verdicts):
    # attach each verdict to its criterion. a criterion the model skipped -> unknown,
    # ids the model made up are ignored
    by_id = {v.criterion_id: v for v in verdicts}
    judged = []
    for c in criteria:
        v = by_id.get(c["criterion_id"])
        judged.append({**c, "verdict": v.verdict if v else "unknown",
                       "reason": v.reason if v else "not judged by the model"})
    counts = {k: sum(c["verdict"] == k for c in judged) for k in ("met", "not_met", "unknown")}
    if counts["not_met"]:
        tier = "likely_excluded"
    elif counts["unknown"]:
        tier = "needs_review"
    else:
        tier = "likely_eligible"
    llm = {"n_met": counts["met"], "n_not_met": counts["not_met"], "n_unknown": counts["unknown"],
           "score": round(counts["met"] / len(judged), 4) if judged else 0.0, "tier": tier}
    return judged, llm


# ---------- step 4: gemini best-trial pick ----------

class RankedTrial(BaseModel):
    nct_id: str
    summary: str


class BestTrial(BaseModel):
    best_nct_id: str
    reasoning: str
    ranking: list[RankedTrial]


BEST_PROMPT = """You help a clinical trial coordinator pick the trial that best matches a patient.
For each candidate trial you get two signals:
- semantic: how closely the trial's inclusion criteria match the patient by embedding
  similarity (score 0-1, higher = more of its criteria are relevant to this patient)
- llm check: every inclusion criterion judged met / not_met / unknown, with reasons,
  and a tier (likely_eligible / needs_review / likely_excluded)
Weigh the llm check most: a trial with not_met criteria is a poor match even if its
semantic score is high. Prefer more met criteria and fewer unknowns, then use the semantic
score. A trial with no met criteria (only unknowns) has no evidence it fits - rank it below
trials whose criteria the patient actually meets.
Return:
- best_nct_id: the best trial's id, exactly as given
- reasoning: 3-5 sentences for the coordinator - why this trial, citing specific
  criteria and patient values, and which unknown criteria still need to be verified.
  if no trial is a good match, still pick the closest and say the patient likely doesn't qualify
- ranking: every candidate trial, best first, each w a one-sentence summary

PATIENT RECORD (json):
{patient}

CANDIDATE TRIALS (json):
{trials}"""


def pick_best(patient, trials):
    # compact view of each trial for the prompt: scores + only the criteria that matter
    # for the decision (not_met / unknown), to keep the prompt short
    view = [{
        "nct_id": t["nct_id"], "title": t["brief_title"], "phase": t["phase"],
        "semantic_score": t["semantic"]["score"], "llm_check": t["llm"],
        "not_met": [{"criterion": c["text"], "reason": c["reason"]}
                    for c in t["criteria"] if c["verdict"] == "not_met"],
        "unknown": [{"criterion": c["text"], "reason": c["reason"]}
                    for c in t["criteria"] if c["verdict"] == "unknown"],
    } for t in trials]
    prompt = BEST_PROMPT.format(patient=json.dumps(patient, ensure_ascii=False),
                                trials=json.dumps(view, ensure_ascii=False))
    return generate_json(prompt, BestTrial)


def fallback_order(trials):
    # used if the model's ranking is missing trials: tier, then llm score, then semantic
    return sorted(trials, key=lambda t: (TIER_ORDER[t["llm"]["tier"]], -t["llm"]["score"],
                                         -t["semantic"]["score"]))


# ---------- step 5: confirm the pick w all criteria (incl. exclusion) ----------

class ExclusionVerdict(BaseModel):
    criterion_id: str
    verdict: Literal["applies", "does_not_apply", "unknown"]
    reason: str


class Confirmation(BaseModel):
    exclusion_verdicts: list[ExclusionVerdict]
    decision: Literal["confirmed", "needs_review", "not_confirmed"]
    clinical_reasoning: str
    patient_explanation: str


CONFIRM_PROMPT = """You confirm whether a patient matches a clinical trial, using ALL of the trial's criteria.
The inclusion criteria were already checked; their verdicts are given - re-read them and
correct any you disagree with in your reasoning. Now also check every EXCLUSION criterion:
- "applies": the record shows the patient has this exclusion -> they can't enroll
- "does_not_apply": the record shows the patient doesn't have it
- "unknown": the record doesn't have the information. null/missing means unknown
"Other criteria" weren't labeled inclusion or exclusion - take them into account too.
Today's date is {today} (for time windows). Judge only from the record; don't invent facts.

decision:
- "not_confirmed" if any exclusion applies or any inclusion criterion is not met
- otherwise "needs_review" if anything important is unknown
- otherwise "confirmed"
clinical_reasoning: 3-6 sentences for the trial coordinator: the decision, the key criteria
  and patient values behind it, and exactly what must be verified before enrollment.
patient_explanation: written TO the patient ("you"), in plain language (no jargon or
  abbreviations without explaining them, about 8th-grade reading level), 4-7 sentences:
  what the trial is studying, why it may fit them, what still needs to be checked, and that
  their care team makes the final decision. Warm and honest - no promises of eligibility or
  benefit, no medical advice, no criterion ids. If not_confirmed, gently explain why it's not
  a fit.

PATIENT RECORD (json):
{patient}

TRIAL {nct_id}: {title}

INCLUSION CRITERIA (with earlier verdicts):
{inclusion}

EXCLUSION CRITERIA (judge each, use the criterion_id exactly as given):
{exclusion}

OTHER CRITERIA:
{other}"""


def trial_criteria_by_section(conn, nct_id):
    rows = conn.execute(
        "select criterion_id, section, position, text from criteria where nct_id = %s order by position",
        (nct_id,),
    ).fetchall()
    return ([r for r in rows if r["section"] == "exclusion"],
            [r for r in rows if r["section"] not in ("inclusion", "exclusion")])


def confirm_trial(patient, trial, exclusion, other):
    prompt = CONFIRM_PROMPT.format(
        today=date.today().isoformat(),
        patient=json.dumps(patient, ensure_ascii=False),
        nct_id=trial["nct_id"],
        title=trial["brief_title"],
        inclusion="\n".join(f"- {c['text']} -> {c['verdict']}: {c['reason']}" for c in trial["criteria"]) or "(none)",
        exclusion="\n".join(f"[{c['criterion_id']}] {c['text']}" for c in exclusion) or "(none)",
        other="\n".join(f"- {c['text']}" for c in other) or "(none)",
    )
    return generate_json(prompt, Confirmation)


def check_confirmation(trial, exclusion, confirmation):
    # attach verdicts to the exclusion criteria (skipped by the model -> unknown), and make
    # sure the decision follows the rules even if the model's doesn't: an exclusion that
    # applies, an inclusion not met, or no inclusion met at all (= no evidence the patient
    # fits, e.g. a trial whose only "criterion" is a heading) always means not_confirmed
    by_id = {v.criterion_id: v for v in confirmation.exclusion_verdicts}
    judged = [{**c, "verdict": by_id[c["criterion_id"]].verdict if c["criterion_id"] in by_id else "unknown",
               "reason": by_id[c["criterion_id"]].reason if c["criterion_id"] in by_id else "not judged by the model"}
              for c in exclusion]
    if (any(c["verdict"] == "applies" for c in judged) or trial["llm"]["n_not_met"]
            or not trial["llm"]["n_met"]):
        rule_decision = "not_confirmed"
    elif any(c["verdict"] == "unknown" for c in judged) or trial["llm"]["n_unknown"]:
        rule_decision = "needs_review"
    else:
        rule_decision = "confirmed"
    strictness = ["confirmed", "needs_review", "not_confirmed"]
    decision = max(confirmation.decision, rule_decision, key=strictness.index)
    return judged, decision, decision != confirmation.decision


NO_MATCH_EXPLANATION = (
    "We looked through the clinical trials currently in our system, but none of them seem to "
    "fit your situation right now. This doesn't mean there are no options for you - new trials "
    "open often, and your care team can help look for ones that match your type of cancer and "
    "treatment history."
)


def confirm_one(patient, trial):
    with get_connection() as conn:
        exclusion, other = trial_criteria_by_section(conn, trial["nct_id"])
    confirmation = confirm_trial(patient, trial, exclusion, other)
    judged, decision, overridden = check_confirmation(trial, exclusion, confirmation)
    log.info("  [5] %s: %d exclusion criteria -> %s -> %s%s", trial["nct_id"], len(judged),
             {k: sum(c["verdict"] == k for c in judged) for k in ("applies", "does_not_apply", "unknown")},
             decision, " (model's decision overridden)" if overridden else "")
    return {
        "nct_id": trial["nct_id"], "brief_title": trial["brief_title"], "decision": decision,
        # true if the model said a softer decision than its own verdicts allow
        "decision_overridden": overridden,
        "clinical_reasoning": confirmation.clinical_reasoning,
        "patient_explanation": confirmation.patient_explanation,
        "exclusion_criteria": [{k: c[k] for k in ("criterion_id", "position", "text", "verdict", "reason")}
                               for c in judged],
    }


def confirm(patient, ranked_trials):
    # step 5: confirm the top MAX_CONFIRM_TRIES trials (in parallel, so a rejected pick
    # doesn't add a whole extra round trip) and return the best-ranked one that isn't rejected.
    # "tried" keeps every confirmed trial's full result (decision, clinical_reasoning,
    # exclusion verdicts), in ranking order, so the top trials can all be shown
    top = ranked_trials[:MAX_CONFIRM_TRIES]
    with ThreadPoolExecutor(max_workers=len(top)) as pool:
        results = list(pool.map(lambda t: confirm_one(patient, t), top))
    tried = results
    for r in results:
        if r["decision"] != "not_confirmed":
            return {**r, "tried": tried}
    # all rejected: no match. each rejected trial's own explanation stays in "rejected"
    return {"nct_id": None, "brief_title": None, "decision": "no_match", "decision_overridden": False,
            "clinical_reasoning": "None of the top-ranked trials passed the full criteria check; "
                                  "see rejected[] for why each one doesn't fit.",
            "patient_explanation": NO_MATCH_EXPLANATION, "exclusion_criteria": [],
            "tried": tried, "rejected": results}


# ---------- pipeline ----------

def candidate_trials(conn, nct_ids):
    trials = conn.execute(
        "select nct_id, brief_title, overall_status, phase from trials where nct_id = any(%s)",
        (nct_ids,),
    ).fetchall()
    criteria = conn.execute(
        "select criterion_id, nct_id, position, text from criteria "
        "where nct_id = any(%s) and section = 'inclusion' order by nct_id, position",
        (nct_ids,),
    ).fetchall()
    by_trial = {t["nct_id"]: {**t, "criteria": []} for t in trials}
    for c in criteria:
        by_trial[c["nct_id"]]["criteria"].append(c)
    return by_trial


def match(patient, k=DEFAULT_K):
    timings, start = {}, time.monotonic()

    def lap(step):
        nonlocal start
        timings[step] = round(time.monotonic() - start, 2)
        start = time.monotonic()

    # step 1: retrieve
    log.info("matching patient %s (k=%d, model %s)", patient.get("patient_id"), k, MATCH_MODEL)
    retrieval = retrieve(patient, k)
    lap("retrieve")
    log.info("[1] retrieved %d criteria from %d trials in %.1fs", len(retrieval["criteria"]),
             len({c["nct_id"] for c in retrieval["criteria"]}), timings["retrieve"])
    if not retrieval["criteria"]:
        raise HTTPException(status_code=404, detail="no criteria retrieved - are criteria embedded?")
    similarity = {c["criterion_id"]: c["similarity"] for c in retrieval["criteria"]}

    # step 2: semantic score, keep the best MAX_CANDIDATES trials
    nct_ids = sorted({c["nct_id"] for c in retrieval["criteria"]})
    with get_connection() as conn:
        trials = candidate_trials(conn, nct_ids)
    semantic = semantic_scores(retrieval["criteria"],
                               {n: len(t["criteria"]) for n, t in trials.items()})
    candidates = sorted(trials.values(), key=lambda t: -semantic[t["nct_id"]]["score"])[:MAX_CANDIDATES]
    lap("semantic")
    log.info("[2] %d candidate trials by semantic score: %s", len(candidates),
             ", ".join(f"{t['nct_id']}={semantic[t['nct_id']]['score']:.3f}" for t in candidates))
    log.info("[3] gemini inclusion check, %d trials (%d at a time)...", len(candidates), MAX_PARALLEL)

    # step 3: gemini checks each candidate trial's inclusion criteria, all trials in parallel
    try:
        with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
            verdicts = list(pool.map(lambda t: judge_trial(patient, t, t["criteria"]), candidates))
    except (errors.APIError, RuntimeError) as e:
        raise HTTPException(status_code=502, detail=f"criterion check failed: {e}")
    results = []
    for trial, trial_verdicts in zip(candidates, verdicts):
        judged, llm = summarize_verdicts(trial["criteria"], trial_verdicts)
        for c in judged:
            c["retrieved"] = c["criterion_id"] in similarity
            c["similarity"] = similarity.get(c["criterion_id"])
            del c["nct_id"]
        results.append({**trial, "semantic": semantic[trial["nct_id"]], "llm": llm, "criteria": judged})
    lap("inclusion_check")
    log.info("[3] inclusion check done in %.1fs: %s", timings["inclusion_check"],
             ", ".join(f"{t['nct_id']}={t['llm']['tier']}" for t in results))

    # step 4: gemini picks the best trial
    try:
        best = pick_best(patient, results)
    except (errors.APIError, RuntimeError) as e:
        raise HTTPException(status_code=502, detail=f"best-trial pick failed: {e}")
    lap("best_pick")
    log.info("[4] best pick: %s (%.1fs)", best.best_nct_id, timings["best_pick"])
    by_id = {t["nct_id"]: t for t in results}
    ranked_ids = [r.nct_id for r in best.ranking if r.nct_id in by_id]
    summaries = {r.nct_id: r.summary for r in best.ranking}
    # model's ranking, then any trials it left out (in fallback order)
    order = list(dict.fromkeys(ranked_ids + [t["nct_id"] for t in fallback_order(results)]))
    best_id = best.best_nct_id if best.best_nct_id in by_id else order[0]
    # the model's pick goes first, even if its ranking listed it lower
    order = [best_id] + [n for n in order if n != best_id]

    # step 5: confirm w exclusion criteria (falls back to the next trials if rejected)
    log.info("[5] confirming top %d w all criteria: %s", MAX_CONFIRM_TRIES, order[:MAX_CONFIRM_TRIES])
    try:
        final = confirm(patient, [by_id[n] for n in order])
    except (errors.APIError, RuntimeError) as e:
        raise HTTPException(status_code=502, detail=f"confirmation failed: {e}")
    lap("confirmation")
    log.info("[5] final: %s -> %s (%.1fs) | total %.1fs", final["nct_id"], final["decision"],
             timings["confirmation"], sum(timings.values()))

    return {
        "patient_id": patient.get("patient_id"),
        "model": MATCH_MODEL,
        "retrieval": {"k": k, "embedding_model": retrieval["model"], "query_text": retrieval["query_text"],
                      "criteria": retrieval["criteria"]},  # the top-k from step 1
        # the final answer: confirmed trial + reasoning for the coordinator and the patient
        "match": final,
        # step 4's pick from inclusion criteria only (before the exclusion check)
        "inclusion_pick": {"nct_id": best_id, "brief_title": by_id[best_id]["brief_title"],
                           "reasoning": best.reasoning},
        "trials": [{"rank": i + 1, "summary": summaries.get(n), **by_id[n]} for i, n in enumerate(order)],
        "timings_s": timings,  # seconds per step, for tuning
    }


@router.post("/patients/match")
def match_patient(
    patient: dict = Body(..., description="patient json, same shape as chatgpt_patients.json"),
    k: int = DEFAULT_K,
):
    # what the frontend calls when a patient is submitted ("Find Candidate Trials")
    return match(patient, k)


@router.get("/patients/{patient_id}/match")
def match_stored_patient(patient_id: str, k: int = DEFAULT_K):
    # same, for a patient already in the patients table (e.g. synthetic P001-P100)
    with get_connection() as conn:
        row = conn.execute("select record from patients where patient_id = %s", (patient_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"patient {patient_id} not found")
    return match(row["record"], k)
