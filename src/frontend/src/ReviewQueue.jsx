import { useEffect, useRef, useState } from "react";

import { patientLine } from "./patient";
import { DECISION_LABELS, VERDICT_ICONS, answerKey, inclusionOf, reviewQueue } from "./review";

// answer buttons per section, in the order shown
const CHOICES = {
  inclusion: [["met", "Met"], ["not_met", "Not met"], ["unknown", "Still unknown"]],
  exclusion: [["applies", "Applies (exclude)"], ["does_not_apply", "Doesn't apply"], ["unknown", "Still unknown"]],
};
const ANSWER_LABELS = { met: "Met", not_met: "Not met", applies: "Applies", does_not_apply: "Doesn't apply", unknown: "Unknown" };

// review queue: every criterion the model marked unknown in the top 3 trials, for the coordinator
// to answer. result = the original match result (what the model said), reviewed = the same result
// w the saved answers applied (applyReviews), answers = saved answers, onSave(answers for one trial)
export default function ReviewQueue({ patient, result, reviewed, loading, answers, onSave }) {
  const [showExcluded, setShowExcluded] = useState(false);

  if (!patient || (!result && !loading)) {
    return <Message text="Find candidate trials for a patient first. Criteria the model couldn't resolve will show up here." />;
  }
  if (!result) return <Message text="Matching in progress… the review queue fills in when it finishes." />;

  const queue = reviewQueue(result);
  const open = queue.filter((e) => !e.excluded && e.items.length > 0);
  const excluded = queue.filter((e) => e.excluded);
  const statusOf = (nctId) => reviewed.match.tried.find((t) => t.nct_id === nctId);

  // top line: trials still needing review, and their criteria still unanswered
  const pending = open.filter((e) => statusOf(e.trial.nct_id).decision === "needs_review");
  const nCriteria = pending.reduce((n, e) => n + e.items.filter(
    (c) => (answers[answerKey(e.trial.nct_id, c.criterion_id)] ?? "unknown") === "unknown").length, 0);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Review Queue</h1>
          <p className="muted">{patientLine(patient)}</p>
        </div>
      </div>
      <p className="notice">
        These criteria couldn't be checked: the patient record doesn't have the information. Answer each one
        and click <b>Save answers</b>. The trial will move to <b>Confirmed</b>, <b>Not a match</b>, or stay
        in <b>Needs review</b>.
      </p>
      <div className="pills">
        <span className="pill">
          <b>{pending.length}</b> {pending.length === 1 ? "trial" : "trials"} to check · <b>{nCriteria}</b>{" "}
          {nCriteria === 1 ? "criterion" : "criteria"}
        </span>
      </div>

      {open.length === 0 && (
        <section className="card">
          <div className="card-body">
            <p className="muted">Nothing to review: the model resolved every criterion of the top trials that are still a match.</p>
          </div>
        </section>
      )}
      {open.map((e) => (
        <ReviewTrial key={e.trial.nct_id} entry={e} status={statusOf(e.trial.nct_id)}
          inclusion={inclusionOf(reviewed, e.trial.nct_id)} answers={answers} onSave={onSave} />
      ))}

      {excluded.length > 0 && (
        <section className="card">
          <h2>{excluded.map((e) => `#${e.rank}`).join(" · ")} — Already not a match</h2>
          <div className="card-body">
            <ul className="excluded-list">
              {excluded.map((e) => (
                <li key={e.trial.nct_id}>
                  <b>{e.trial.brief_title}</b> <span className="muted">({e.trial.nct_id})</span>
                  <span className="muted"> — {failReason(e.trial, inclusionOf(result, e.trial.nct_id))}</span>
                </li>
              ))}
            </ul>
            <p className="reasoning">
              {excluded.length === 1 ? "It's" : "They're"} already excluded, so unknown criteria can't change
              that and are hidden from the queue.{" "}
              <button className="link inline" onClick={() => setShowExcluded(!showExcluded)}>
                {showExcluded ? "Hide" : "Show anyway"}
              </button>
            </p>
          </div>
        </section>
      )}
      {showExcluded && excluded.filter((e) => e.items.length > 0).map((e) => (
        <ReviewTrial key={e.trial.nct_id} entry={e} status={statusOf(e.trial.nct_id)}
          inclusion={inclusionOf(reviewed, e.trial.nct_id)} answers={answers} readOnly />
      ))}
    </>
  );
}

// one trial's unknown criteria w answer buttons. picks are a draft until "Save answers"
function ReviewTrial({ entry, status, inclusion, answers, onSave, readOnly }) {
  const { trial, rank, chosen, items } = entry;
  const saved = (c) => answers[answerKey(trial.nct_id, c.criterion_id)] ?? "unknown";
  const [draft, setDraft] = useState(() => Object.fromEntries(items.map((c) => [c.criterion_id, saved(c)])));
  const dirty = items.some((c) => draft[c.criterion_id] !== saved(c));
  // the status badge pulses when saved answers change the trial's status (not when the page opens).
  // a new key each time remounts the badge, so its css animation plays again
  const lastDecision = useRef(status.decision);
  const [changes, setChanges] = useState(0);
  useEffect(() => {
    if (lastDecision.current !== status.decision) {
      lastDecision.current = status.decision;
      setChanges((n) => n + 1);
    }
  }, [status.decision]);

  function save() {
    onSave(Object.fromEntries(items.map((c) => [answerKey(trial.nct_id, c.criterion_id), draft[c.criterion_id]])));
  }

  return (
    <section className={chosen ? "card trial chosen" : "card trial"}>
      <h2>#{rank}{chosen && <span className="best-label">★ Best match</span>}</h2>
      <div className="card-body review-head">
        <div className="trial-head">
          <div>
            <a className="trial-title" href={`https://clinicaltrials.gov/study/${trial.nct_id}`} target="_blank" rel="noreferrer">
              {trial.brief_title}
            </a>
            <p className="muted">{trial.nct_id}</p>
            <p className="muted">{countLine(inclusion, status)}</p>
          </div>
          <span key={changes} className={`badge ${status.decision}${changes ? " badge-changed" : ""}`}>
            {DECISION_LABELS[status.decision]}
          </span>
        </div>
      </div>
      {items.map((c) => {
        const answer = draft[c.criterion_id];
        return (
          <div key={c.criterion_id} className="review-item">
            <div className="review-side">
              <span className={`verdict ${answer}`}>
                <span className="verdict-icon" aria-hidden="true">{VERDICT_ICONS[answer]}</span>
                {ANSWER_LABELS[answer]}
              </span>
              <span className="section-label">{c.section}</span>
            </div>
            <div className="review-main">
              <p className="criterion-text">{c.text}</p>
              <p className="muted"><b>Model:</b> {c.reason}</p>
              {!readOnly && (
                <div className="answer-buttons">
                  {CHOICES[c.section].map(([value, label]) => (
                    <button key={value} className={`answer ${value}${value === answer ? " selected" : ""}`}
                      onClick={() => setDraft({ ...draft, [c.criterion_id]: value })}>
                      {label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        );
      })}
      {!readOnly && (
        <div className="review-foot">
          <span className="muted">{dirty ? "Unsaved changes" : "All answers saved"}</span>
          <button className="primary small" disabled={!dirty} onClick={save}>Save answers</button>
        </div>
      )}
    </section>
  );
}

// "Inclusion 2 met · 3 unknown | Exclusion 6 don't apply · 2 unknown → ..." from the current verdicts
function countLine(inclusion, status) {
  const count = (list, verdict) => list.filter((c) => c.verdict === verdict).length;
  const part = (label, list, kinds) => `${label} ` + kinds
    .map(([v, word]) => [count(list, v), word]).filter(([n]) => n > 0)
    .map(([n, word]) => `${n} ${word}`).join(" · ");
  const inc = part("Inclusion", inclusion, [["met", "met"], ["not_met", "not met"], ["unknown", "unknown"]]);
  const exc = part("Exclusion", status.exclusion_criteria,
    [["applies", "apply"], ["does_not_apply", "don't apply"], ["unknown", "unknown"]]);
  const next = { needs_review: "resolving these decides the trial", confirmed: "all criteria resolved",
    not_confirmed: "a criterion rules the patient out" }[status.decision];
  return `${inc}  |  ${exc}  →  ${next}`;
}

// short reason an excluded trial is out: the first criterion that fails
function failReason(trial, inclusion) {
  const fail = inclusion.find((c) => c.verdict === "not_met") ?? trial.exclusion_criteria.find((c) => c.verdict === "applies");
  if (!fail) return "excluded by the model's final check";
  const text = fail.text.length > 110 ? `${fail.text.slice(0, 110)}…` : fail.text;
  return `${fail.verdict === "not_met" ? "inclusion not met" : "exclusion applies"}: ${text}`;
}

function Message({ text }) {
  return (
    <>
      <div className="page-head"><h1>Review Queue</h1></div>
      <section className="card"><div className="card-body"><p className="muted">{text}</p></div></section>
    </>
  );
}
