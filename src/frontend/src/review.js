// coordinator review of the criteria the model marked "unknown" in the top 3 trials.
// answers = { "<nct_id>:<criterion_id>": verdict } - the coordinator's saved answers,
// inclusion: "met" | "not_met" | "unknown", exclusion: "applies" | "does_not_apply" | "unknown"

export const DECISION_LABELS = {
  confirmed: "Confirmed",
  needs_review: "Needs review",
  not_confirmed: "Not a match",
};

// icon shown before each verdict word, so the outcome doesn't rely on color alone.
// ✓ = good for the patient (met / exclusion doesn't apply), ✗ = rules them out, ? = unknown
export const VERDICT_ICONS = { met: "✓", does_not_apply: "✓", not_met: "✗", applies: "✗", unknown: "?" };

export const answerKey = (nctId, criterionId) => `${nctId}:${criterionId}`;

// a trial's inclusion criteria live in result.trials (step 3), exclusion in match.tried (step 5)
export const inclusionOf = (result, nctId) => result.trials.find((t) => t.nct_id === nctId)?.criteria ?? [];

// same rules as check_confirmation() in src/api/matching_api.py:
// an exclusion that applies, an inclusion not met, or no inclusion met at all -> not a match,
// otherwise anything still unknown -> needs review, otherwise confirmed
export function decide(inclusion, exclusion) {
  if (exclusion.some((c) => c.verdict === "applies") || inclusion.some((c) => c.verdict === "not_met")
      || !inclusion.some((c) => c.verdict === "met")) return "not_confirmed";
  if ([...inclusion, ...exclusion].some((c) => c.verdict === "unknown")) return "needs_review";
  return "confirmed";
}

// criteria w the coordinator's answers swapped in for the model's verdicts.
// reviewed: true marks the ones a coordinator decided
function withAnswers(nctId, criteria, answers) {
  return criteria.map((c) => {
    const a = answers[answerKey(nctId, c.criterion_id)];
    return a && a !== "unknown" ? { ...c, verdict: a, reviewed: true } : c;
  });
}

// the match result as the coordinator's answers leave it: verdicts replaced and each top-3
// trial's decision recomputed. used by both the candidate trials page and the review queue
export function applyReviews(result, answers) {
  if (!result) return result;
  const trials = result.trials.map((t) => ({ ...t, criteria: withAnswers(t.nct_id, t.criteria ?? [], answers) }));
  const tried = result.match.tried.map((t) => {
    const exclusion = withAnswers(t.nct_id, t.exclusion_criteria, answers);
    const inclusion = trials.find((x) => x.nct_id === t.nct_id)?.criteria ?? [];
    const reviewed = [...inclusion, ...exclusion].some((c) => c.reviewed);
    // trials w no answers keep the model's decision. already-excluded trials stay excluded -
    // answering their unknowns can't undo a criterion that already fails
    const decision = reviewed && t.decision !== "not_confirmed" ? decide(inclusion, exclusion) : t.decision;
    return { ...t, exclusion_criteria: exclusion, decision, reviewed };
  });
  const allOut = tried.length > 0 && tried.every((t) => t.decision === "not_confirmed");
  return { ...result, trials, match: { ...result.match, tried, decision: allOut ? "no_match" : result.match.decision } };
}

// the queue, from the ORIGINAL result (so answered criteria stay listed and can be changed):
// one entry per top-3 trial w the criteria the model marked unknown, in ranking order
export function reviewQueue(result) {
  return result.match.tried.map((t, i) => ({
    trial: t,
    rank: i + 1,
    chosen: t.nct_id === result.match.nct_id,
    excluded: t.decision === "not_confirmed",
    items: [
      ...inclusionOf(result, t.nct_id).filter((c) => c.verdict === "unknown").map((c) => ({ ...c, section: "inclusion" })),
      ...t.exclusion_criteria.filter((c) => c.verdict === "unknown").map((c) => ({ ...c, section: "exclusion" })),
    ],
  }));
}
