import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Literal

from auth import current_user
from fastapi import APIRouter, Body, Depends, HTTPException
from google.genai import errors, types
from patients_api import stored_patient
from pydantic import BaseModel
from rag_filters import TAG_MODEL, TAG_VERSION
from retrieval_api import DEFAULT_K, get_genai_client, retrieve
from trials_api import get_connection

router = APIRouter()
# step-by-step progress; shows in `docker compose logs api` and in try_match.py
log = logging.getLogger("triage.matching")

# patient -> best matching trial, in 5 steps:
#   1. retrieve: top-k inclusion criteria by embedding similarity (retrieval_api.py), plus the
#      closest trial profiles (title + conditions + summary), after dropping trials the patient
#      fails on age / pregnancy (rag_filters.py)
#   2. semantic score per trial, from the retrieved criteria, merged w the profile search by
#      reciprocal rank fusion; then gemini reranks the retrieved trials from their criteria +
#      qwen tags + summary + the full patient, and the top MAX_CANDIDATES go on (fused order if
#      the rerank is off or fails)
#   3. gemini judges every inclusion criterion of each candidate trial: met / not_met / unknown
#   4. gemini picks the best trial from steps 2 + 3, w reasoning
#   5. gemini confirms that pick against ALL its criteria (adds exclusion) and writes the
#      explanation for the patient. rejected -> next trial in the ranking
MATCH_MODEL = os.environ.get("MATCH_MODEL", "gemini-3.8-flash")
MAX_CANDIDATES = 10  # at most this many trials (best semantic scores) go to the gemini check
MAX_CONFIRM_TRIES = 3  # step 5 tries at most this many trials (in ranking order)
# gemini 3.x "thinks" before answering - more thinking is slower. env var so it can be tuned
THINKING_LEVEL = os.environ.get("MATCH_THINKING_LEVEL", "low")
# step 2 gemini rerank. on by default; ?rerank=false turns it off per request (for the eval)
RERANK = os.environ.get("MATCH_RERANK", "1") == "1"
MAX_PARALLEL = 5  # step 3 calls at once - vertex's shared quota answers 429 to big bursts
# vertex returns 429 when shared capacity is busy -> retry w growing waits (2s, 4s, 8s, ...)
RETRY = types.HttpRetryOptions(attempts=6, initial_delay=2, max_delay=30, http_status_codes=[429, 503])

# tier names match trials.eligibility_tier in ingester/schema.sql
TIER_ORDER = {"likely_eligible": 0, "needs_review": 1, "likely_excluded": 2}
RRF_K = 60  # reciprocal rank fusion constant (the usual value): score = sum of 1 / (RRF_K + rank)
SUMMARY_CHARS = 600  # trial summary length shown to the rerank (some run to thousands of chars)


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


def fuse(*rankings):
    # reciprocal rank fusion of several best-first lists of nct_ids -> one best-first list.
    # a trial high in both searches wins; one found by a single search still gets a place
    score = {}
    for ranking in rankings:
        for rank, n in enumerate(ranking, 1):
            score[n] = score.get(n, 0) + 1 / (RRF_K + rank)
    return sorted(score, key=lambda n: -score[n])


# ---------- step 2b: gemini rerank of the retrieved trials ----------

class RerankedTrial(BaseModel):
    nct_id: str
    relevance: int
    reason: str


class Rerank(BaseModel):
    trials: list[RerankedTrial]


RERANK_PROMPT = """You help pick which clinical trials to check in detail for one patient.
Below are trials found by a similarity search, each w its title, conditions, a short summary of
the study, and the eligibility criteria that matched the patient best - only some of each trial's
criteria; the rest are checked in a later step. Some trials were found by their summary rather
than their criteria (found_by: "summary") - those come w just their few best-matching criteria.
Use the summary to judge what the trial is for (its treatment, setting, purpose) and whether that
fits the patient's situation.
Each criterion comes w tags from a criterion parser: its types (negation / temporal / numeric /
demographic / administrative) and the separate checks it contains (concept, negated, threshold,
time_window). Use them to compare the criterion to the patient record precisely: thresholds
against the patient's values, time windows against treatment dates, negated checks as things
the patient must NOT have. The tags come from a small model and can be wrong - when they
disagree w the criterion text, the text wins.
Score EVERY one of the {n} trials - return exactly {n} entries, not just the best ones.
relevance 0-100, using the whole range so trials can be told apart:
- 80-100: the trial's purpose and the criteria shown fit this patient's disease, subtype, stage
  and treatment history
- 40-79: they partly fit, or are too generic to tell
- 0-39: a criterion shown clearly rules the patient out, or the trial is for a different situation
Generic criteria (age, consent, organ function) say little - weigh disease-specific ones most.
A missing patient value is not a reason to rule a trial out.
reason: one short sentence naming the criteria and patient values you used.
Return every trial, using its nct_id exactly as given.

PATIENT RECORD (json):
{patient}

TRIALS (json):
{trials}"""


def short(text, n=SUMMARY_CHARS):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + " ..."


def rerank_view(retrieved, trial_info=None, found_by=None):
    # retrieved criteria grouped by trial (most similar first), w their tags, for the prompt.
    # trial_info: {nct_id: trials row} for the conditions + summary; found_by: {nct_id: how}
    trial_info, found_by = trial_info or {}, found_by or {}
    trials = {}
    for c in sorted(retrieved, key=lambda c: -c["similarity"]):
        n = c["nct_id"]
        if n not in trials:
            info = trial_info.get(n, {})
            trials[n] = {"nct_id": n, "title": c["brief_title"], "phase": c.get("phase")}
            if info.get("conditions"):
                trials[n]["conditions"] = info["conditions"]
            if info.get("brief_summary"):
                trials[n]["summary"] = short(info["brief_summary"])
            if n in found_by:
                trials[n]["found_by"] = found_by[n]
            trials[n]["criteria"] = []
        t = trials[n]
        crit = {"text": c["text"], "similarity": c["similarity"]}
        if c.get("tag_types") is not None:
            crit["types"] = c["tag_types"]
            crit["checks"] = [{k: v for k, v in item.items() if v not in (None, False)}
                              for item in c.get("tag_items") or []]
        t["criteria"].append(crit)
    return list(trials.values())


def rerank(patient, retrieved, trial_info=None, found_by=None):
    view = rerank_view(retrieved, trial_info, found_by)
    prompt = RERANK_PROMPT.format(n=len(view), patient=json.dumps(patient, ensure_ascii=False),
                                  trials=json.dumps(view, ensure_ascii=False))
    scored = {t.nct_id: {"relevance": max(0, min(100, t.relevance)), "reason": t.reason}
              for t in generate_json(prompt, Rerank).trials}
    missing = {t["nct_id"] for t in view} - set(scored)
    if missing:
        # left-out trials go after every scored one (rerank_order) - effectively dropped
        log.warning("[2] rerank scored %d of %d trials; left out: %s", len(view) - len(missing),
                    len(view), ", ".join(sorted(missing)))
    return scored


def rerank_order(semantic_order, reranked):
    # most relevant first; ties, and trials the model left out (after every scored trial),
    # keep their semantic order. ids the model made up are ignored
    position = {n: i for i, n in enumerate(semantic_order)}
    return sorted(semantic_order, key=lambda n: (-reranked[n]["relevance"] if n in reranked else 1,
                                                 position[n]))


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
Most criteria come w "tags" from a criterion parser: its types and the separate checks it
contains - concept, threshold, time window, and NOT for a negated check (something the patient
must not have). Use them to make sure you check every part, and to compare thresholds and time
windows against the patient's values and dates. The parser is a small model and can be wrong -
when a tag disagrees w the criterion text, the text wins.
reason: one short sentence naming the patient values you used.
Return one verdict per criterion, using its criterion_id exactly as given.

PATIENT RECORD (json):
{patient}

TRIAL {nct_id}: {title}
INCLUSION CRITERIA:
{criteria}"""


def tag_text(c):
    # a criterion's qwen tags as one line, e.g.
    # "types: negation, temporal | checks: chemotherapy NOT (within 6 months); LVEF (>= 50%)"
    if c.get("tag_types") is None:
        return ""
    checks = []
    for item in c.get("tag_items") or []:
        extra = ", ".join(v for v in (item.get("threshold"), item.get("time_window")) if v)
        checks.append(f"{item.get('concept')}{' NOT' if item.get('negated') else ''}"
                      + (f" ({extra})" if extra else ""))
    return (f"types: {', '.join(c['tag_types']) or 'none'}"
            + (f" | checks: {'; '.join(checks)}" if checks else ""))


def criterion_line(c):
    tags = tag_text(c)
    return f"[{c['criterion_id']}] {c['text']}" + (f"\n    tags: {tags}" if tags else "")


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
        criteria="\n".join(criterion_line(c) for c in criteria),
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
        tried = list(pool.map(lambda t: confirm_one(patient, t), top))
    for r in tried:
        if r["decision"] != "not_confirmed":
            return {**r, "tried": tried}
    # all rejected: no match. each rejected trial's own explanation stays in "tried"
    return {"nct_id": None, "brief_title": None, "decision": "no_match", "decision_overridden": False,
            "clinical_reasoning": "None of the top-ranked trials passed the full criteria check; "
                                  "see tried[] for why each one doesn't fit.",
            "patient_explanation": NO_MATCH_EXPLANATION, "exclusion_criteria": [],
            "tried": tried}


# ---------- pipeline ----------

def candidate_trials(conn, nct_ids):
    trials = conn.execute(
        "select nct_id, brief_title, overall_status, phase, conditions, brief_summary "
        "from trials where nct_id = any(%s)",
        (nct_ids,),
    ).fetchall()
    # each criterion w its qwen tags (null if untagged, or stale: text changed since tagging)
    criteria = conn.execute(
        """
        select c.criterion_id, c.nct_id, c.position, c.text,
               l.types as tag_types, l.items as tag_items
        from criteria c
        left join llm_criteria l on l.criterion_id = c.criterion_id and l.text = c.text
            and l.model = %s and l.prompt_version = %s and l.valid_json
        where c.nct_id = any(%s) and c.section = 'inclusion'
        order by c.nct_id, c.position
        """,
        (TAG_MODEL, TAG_VERSION, nct_ids),
    ).fetchall()
    by_trial = {t["nct_id"]: {**t, "criteria": []} for t in trials}
    for c in criteria:
        by_trial[c["nct_id"]]["criteria"].append(c)
    return by_trial


def match(patient, k=DEFAULT_K, demo_filter=None, use_rerank=None, trial_search=None):
    use_rerank = RERANK if use_rerank is None else use_rerank
    timings, start = {}, time.monotonic()

    def lap(step):
        nonlocal start
        timings[step] = round(time.monotonic() - start, 2)
        start = time.monotonic()

    # step 1: retrieve
    log.info("matching patient %s (k=%d, model %s)", patient.get("patient_id"), k, MATCH_MODEL)
    retrieval = retrieve(patient, k, demo_filter, trial_search)
    lap("retrieve")
    filters = retrieval["filters"]
    by_criteria = {c["nct_id"] for c in retrieval["criteria"]}
    by_profile = [t["nct_id"] for t in retrieval["trials"]]
    log.info("[1] retrieved %d criteria from %d trials + %d trial profiles (%d new) in %.1fs "
             "(demo_filter=%s: %d trials removed)",
             len(retrieval["criteria"]), len(by_criteria), len(by_profile),
             len(set(by_profile) - by_criteria), timings["retrieve"], filters["demo_filter"],
             len(filters["excluded_trials"]))
    if not retrieval["criteria"]:
        raise HTTPException(status_code=404, detail="no criteria retrieved - are criteria embedded?")
    # criteria from both searches: the top-k + the best few of each profile-only trial
    retrieved = retrieval["criteria"] + retrieval["trial_criteria"]
    similarity = {c["criterion_id"]: c["similarity"] for c in retrieved}

    # step 2: semantic score + profile search fused, then the gemini rerank picks the MAX_CANDIDATES
    nct_ids = sorted({c["nct_id"] for c in retrieved})
    with get_connection() as conn:
        trials = candidate_trials(conn, nct_ids)
    semantic = semantic_scores(retrieved, {n: len(t["criteria"]) for n, t in trials.items()})
    by_score = sorted((n for n in trials if n in by_criteria), key=lambda n: -semantic[n]["score"])
    # every retrieved trial, best first. profile-only trials w no embedded criteria can't be
    # judged, so they're not in trials
    shortlist = fuse(by_score, [n for n in by_profile if n in trials])
    profile_rank = {n: i for i, n in enumerate(by_profile, 1)}
    found_by = {n: ("criteria+summary" if n in by_criteria and n in profile_rank else
                    "criteria" if n in by_criteria else "summary") for n in shortlist}
    for n in trials:
        semantic[n]["profile_rank"] = profile_rank.get(n)
        semantic[n]["found_by"] = found_by[n]
    lap("semantic")
    reranked = {}
    if use_rerank:
        try:
            reranked = rerank(patient, retrieved, trials, found_by)
            shortlist = rerank_order(shortlist, reranked)
        except (errors.APIError, RuntimeError) as e:
            # the fused order still works - a failed rerank shouldn't fail the whole match
            log.warning("[2] rerank failed, using fused order: %s", e)
        lap("rerank")
    candidates = [trials[n] for n in shortlist[:MAX_CANDIDATES]]
    log.info("[2] %d candidate trials by %s: %s", len(candidates), "gemini rerank" if reranked else "semantic score",
             ", ".join(f"{t['nct_id']}={reranked[t['nct_id']]['relevance'] if t['nct_id'] in reranked else '-'}"
                       f"/{semantic[t['nct_id']]['score']:.3f}" for t in candidates))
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
        results.append({**trial, "semantic": semantic[trial["nct_id"]], "rerank": reranked.get(trial["nct_id"]),
                        "llm": llm, "criteria": judged})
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
                      "filters": filters, "criteria": retrieval["criteria"],  # the top-k from step 1
                      "trials": retrieval["trials"],  # the profile search, best first
                      "trial_criteria": retrieval["trial_criteria"]},
        # step 2's gemini rerank of every retrieved trial (empty if off or failed)
        "rerank": {"enabled": use_rerank, "trials": [{"nct_id": n, **reranked[n]} for n in shortlist if n in reranked]},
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
    demo_filter: bool | None = None,  # None -> env defaults (RAG_DEMO_FILTER, MATCH_RERANK)
    rerank: bool | None = None,
    trial_search: bool | None = None,  # None -> RAG_TRIAL_SEARCH
):
    # what the frontend calls when a patient is submitted ("Find Candidate Trials")
    return match(patient, k, demo_filter, rerank, trial_search)


@router.get("/patients/{patient_id}/match")
def match_stored_patient(patient_id: str, k: int = DEFAULT_K, demo_filter: bool | None = None,
                         rerank: bool | None = None, trial_search: bool | None = None,
                         user: str = Depends(current_user)):
    # same, for a patient already in the patients table: synthetic (P001-P100) or one this user
    # saved. someone else's -> 404 (stored_patient)
    with get_connection() as conn:
        record = stored_patient(conn, patient_id, user)
    return match(record, k, demo_filter, rerank, trial_search)
