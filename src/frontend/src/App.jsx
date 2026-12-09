import { useEffect, useRef, useState } from "react";

import AccountMenu from "./AccountMenu.jsx";
import Collapse from "./Collapse.jsx";
import { fetchMatch, updateSavedResults } from "./api";
import Home from "./Home.jsx";
import PatientProfile from "./PatientProfile.jsx";
import Profile from "./Profile.jsx";
import ReviewQueue from "./ReviewQueue.jsx";
import SaveResults from "./SaveResults.jsx";
import { emptyForm, patientLine, toForm, toPatient } from "./patient";
import { DECISION_LABELS, VERDICT_ICONS, applyReviews } from "./review";

const TABS = ["Patient Profile", "Candidate Trials", "Review Queue"];
// the homepage: not one of the numbered steps, reached from the "Triage" wordmark (and shown first)
const HOME = "Home";
// "My Profile" (account menu): saved results + saved patients. not a step either
const PROFILE = "Profile";

// user / onSignOut come from AuthGate (main.jsx): shown in the top bar w a Sign out button
export default function App({ user, onSignOut }) {
  const [tab, setTab] = useState(HOME);
  const [form, setForm] = useState(emptyForm);
  // patient json as of the last "Find Candidate Trials" click - what matching will receive
  const [submitted, setSubmitted] = useState(null);
  // matching (POST /patients/match) for the submitted patient - takes ~25-90s
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  // when the current matching request started - kept here (not in the loading bar) so the bar
  // doesn't restart when you switch tabs mid-match
  const [startedAt, setStartedAt] = useState(null);
  const [error, setError] = useState(null);
  // coordinator's saved review-queue answers, { "<nct_id>:<criterion_id>": verdict }
  const [answers, setAnswers] = useState({});
  // id of the latest request, so a slow older response can't overwrite a newer one
  const latestRequest = useRef(0);
  // Patient Profile's loaded patient (dropdown), kept here so My Profile can open a saved patient
  const [loadedPatientId, setLoadedPatientId] = useState("");
  // the saved patient the shown result was matched from (null = an unsaved form), and the saved copy
  // of the result if it was saved ({ id, answers }) - for Save results on Candidate Trials
  const [savedPatientId, setSavedPatientId] = useState(null);
  const [saved, setSaved] = useState(null);
  // id of the latest automatic update of a saved result, so an older reply can't overwrite a newer one
  const latestSync = useRef(0);

  async function findTrials(fromSavedPatient = null) {
    const patient = toPatient(form);
    const requestId = ++latestRequest.current;
    setSubmitted(patient);
    setResult(null);
    setAnswers({});
    setSavedPatientId(fromSavedPatient);
    setSaved(null);
    setError(null);
    setLoading(true);
    setStartedAt(Date.now());
    setTab("Candidate Trials");
    scrollToTop();
    try {
      const data = await fetchMatch(patient);
      if (requestId === latestRequest.current) setResult(data);
    } catch (e) {
      if (requestId === latestRequest.current) setError(e.message);
    } finally {
      if (requestId === latestRequest.current) setLoading(false);
    }
  }

  // the result w the coordinator's answers applied - trial statuses update from the review queue
  const reviewed = applyReviews(result, answers);

  // the tabs are the 3 steps of the flow, each w a ✓ once done: the patient was submitted for
  // matching / the match came back / no top trial is still waiting on unknowns
  const done = {
    "Patient Profile": submitted !== null,
    "Candidate Trials": result !== null,
    "Review Queue": reviewed !== null && reviewed.match.tried.every((t) => t.decision !== "needs_review"),
  };

  // switch page and start it at the top (the homepage is long)
  const goTo = (t) => { setTab(t); scrollToTop(); };

  // Review Queue "Save answers": apply them on screen, and if this result is saved on the profile,
  // update the saved copy too, so it always matches what's shown. if that update fails, the saved
  // copy stays behind and Candidate Trials offers "Update saved results" to retry
  async function saveReviewAnswers(trialAnswers) {
    const next = { ...answers, ...trialAnswers };
    setAnswers(next);
    if (!saved) return;
    const syncId = ++latestSync.current;
    try {
      const out = await updateSavedResults(saved.id, next);
      if (syncId === latestSync.current) setSaved({ id: out.match_id, answers: out.answers });
    } catch {
      // left out of sync on purpose: the Save results button shows "Update saved results"
    }
  }

  // My Profile -> a saved result: show it on Candidate Trials as it was saved, w/o a new matching run
  function openSavedResult(r) {
    latestRequest.current += 1; // a match still running must not replace it
    setSubmitted(r.patient);
    setResult(r.result);
    setAnswers(r.answers);
    setError(null);
    setLoading(false);
    setSavedPatientId(r.patient_id);
    setSaved({ id: r.match_id, answers: r.answers });
    goTo("Candidate Trials");
  }

  // My Profile -> a saved patient: load it into Patient Profile (the form shows the ID they typed)
  function openSavedPatient(p) {
    setForm(toForm({ ...p, patient_id: p.label ?? "" }));
    setLoadedPatientId(p.patient_id);
    goTo("Patient Profile");
  }

  return (
    <>
      <header className="topbar">
        <button type="button" className="brand" aria-label="Triage home" onClick={() => goTo(HOME)}>
          Triage
          <img src="/favicon.png" alt="" className="brand-logo" />
        </button>
        <nav className="steps">
          {TABS.map((t, i) => (
            <span key={t} className="step-wrap">
              {i > 0 && <span className="step-arrow" aria-hidden="true">›</span>}
              <button className={`tab${t === tab ? " active" : ""}${done[t] ? " done" : ""}`}
                aria-current={t === tab ? "step" : undefined} onClick={() => goTo(t)}>
                {/* number, or ✓ once the step is done. aria-hidden: the button's name stays the page name */}
                <span className="step-num" aria-hidden="true">{done[t] ? <DrawnCheck /> : i + 1}</span>
                {t}
              </button>
            </span>
          ))}
        </nav>
        {user && <AccountMenu user={user} onSignOut={onSignOut} onProfile={() => goTo(PROFILE)} />}
      </header>
      {tab === HOME && <Home onNavigate={goTo} />}
      {tab !== HOME && <div className={`page-wrap page-step-${TABS.indexOf(tab) + 1}`}><main>
        {tab === PROFILE && <Profile user={user} onOpenResult={openSavedResult} onOpenPatient={openSavedPatient} />}
        {tab === "Patient Profile" && (
          <PatientProfile form={form} setForm={setForm} onSubmit={findTrials}
            loadedId={loadedPatientId} setLoadedId={setLoadedPatientId} />
        )}
        {tab === "Candidate Trials" && (
          <CandidateTrials patient={submitted} result={reviewed} loading={loading} startedAt={startedAt} error={error}
            onEdit={() => goTo("Patient Profile")}
            onReview={() => goTo("Review Queue")}
            saveControl={result && (
              // keyed by the shown result: a new match or a reopened one starts w a fresh button
              <SaveResults key={saved?.id ?? `run-${latestRequest.current}`} patient={submitted} result={result}
                answers={answers} savedPatientId={savedPatientId} saved={saved}
                onSaved={(r) => { setSaved({ id: r.match_id, answers: r.answers }); setSavedPatientId(r.patient_id); }} />
            )} />
        )}
        {tab === "Review Queue" && (
          <ReviewQueue patient={submitted} result={result} reviewed={reviewed} loading={loading} answers={answers}
            onSave={saveReviewAnswers} />
        )}
      </main></div>}
    </>
  );
}

// scroll to the top of the page when switching pages: smooth, or instant for people who ask their
// system for less motion (same rule as the homepage's section jumps)
export function scrollToTop() {
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  window.scrollTo({ top: 0, behavior: reduce ? "auto" : "smooth" });
}

// the ✓ in a finished step's header circle: drawn left to right when it appears (the circle fills
// first), like the homepage's scroll arrow. it only mounts when the step becomes done, so it draws
// once per completion, not on every tab switch
function DrawnCheck() {
  return (
    <svg className="drawn-check" viewBox="0 0 12 12" width="12" height="12" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2.5 6.4 5 8.8 9.6 3.4" pathLength="1" />
    </svg>
  );
}

// result of matching the submitted patient: the top 3 trials from the final check, best match highlighted
function CandidateTrials({ patient, result, loading, startedAt, error, onEdit, onReview, saveControl }) {
  if (!patient) {
    return <Placeholder title="Candidate Trials" text="Fill in a patient profile and click Find Candidate Trials." />;
  }
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Candidate Trials</h1>
          <p className="muted">{patientLine(patient)}</p>
          {result && (
            <p className="page-note">
              Expand each trial to see the reasoning and how each inclusion and exclusion criterion is met.
            </p>
          )}
        </div>
        {/* only once matches are shown - hidden while matching runs */}
        {result && (
          <div className="head-buttons">
            <button className="secondary" onClick={onEdit}>Edit patient</button>
            <button className="primary" onClick={onReview}>Resolve unknowns →</button>
            {saveControl}
          </div>
        )}
      </div>
      {loading && <MatchingProgress startedAt={startedAt} />}
      {error && (
        <section className="card">
          <div className="card-body"><p className="error">Matching failed: {error}</p></div>
        </section>
      )}
      {result?.match.decision === "no_match" && (
        <section className="card no-match">
          <h2>No matching trial</h2>
          <div className="card-body">
            <p className="reasoning">
              None of the top {result.match.tried.length} trials passed the final check with all
              criteria, including exclusions. The reason for each is in its card below.
            </p>
          </div>
        </section>
      )}
      {result && result.match.tried.map((trial, i) => (
        <TrialCard key={trial.nct_id} trial={trial} rank={i + 1} chosen={trial.nct_id === result.match.nct_id}
          inclusion={result.trials.find((t) => t.nct_id === trial.nct_id)?.criteria ?? []} />
      ))}
      {result && <OtherCandidates result={result} />}
    </>
  );
}

// loading bar while POST /patients/match runs. the api sends no progress updates, so the bar is
// estimated from elapsed time: it eases toward 95% (~60% at 30s, ~82% at 60s) and never hits
// 100% on its own - the page swaps to the results as soon as they arrive
function MatchingProgress({ startedAt }) {
  const elapsed = () => (Date.now() - startedAt) / 1000;
  const [seconds, setSeconds] = useState(elapsed);
  useEffect(() => {
    const timer = setInterval(() => setSeconds(elapsed()), 250);
    return () => clearInterval(timer);
  }, [startedAt]);
  const percent = Math.round(95 * (1 - Math.exp(-seconds / 30)));
  return (
    <section className="card">
      <div className="card-body loading">
        <span className="loading-title">Matching trials…</span>
        <div className="progress" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
          <div className="progress-fill" style={{ width: `${percent}%` }} />
        </div>
        <p className="muted">{Math.floor(seconds)}s elapsed · this usually takes 25–90 seconds</p>
      </div>
    </section>
  );
}

// the rest of the ranked candidates (result.trials[], up to 10 in all). only their inclusion
// criteria were checked - the final check w exclusion criteria ran on the top 3 alone
function OtherCandidates({ result }) {
  // the whole card collapses to just its header - open by default, click the header (or caret) to toggle
  const [open, setOpen] = useState(true);
  const confirmed = new Set(result.match.tried.map((t) => t.nct_id));
  const others = result.trials.filter((t) => !confirmed.has(t.nct_id));
  if (others.length === 0) return null;
  return (
    <section className={open ? "card" : "card collapsed"}>
      <h2 className="trial-band" onClick={() => setOpen(!open)}>
        Other candidate trials ({others.length})
        <button className="caret" aria-expanded={open} aria-label={open ? "Collapse" : "Expand"}>▾</button>
      </h2>
      <Collapse open={open}>
        <div className="card-body">
          {others.map((t) => (
            <div key={t.nct_id} className="candidate-row">
              <span className="candidate-rank">#{t.rank}</span>
              <div className="candidate-main">
                <a className="trial-title" href={`https://clinicaltrials.gov/study/${t.nct_id}`} target="_blank" rel="noreferrer">
                  {t.brief_title}
                </a>
                <p className="muted">{t.nct_id}{t.summary && ` · ${t.summary}`}</p>
              </div>
              <span className="badge needs_review">Needs review (exclusions not checked)</span>
            </div>
          ))}
        </div>
      </Collapse>
    </section>
  );
}

const VERDICT_LABELS = {
  met: "Met",
  not_met: "Not met",
  applies: "Applies",
  does_not_apply: "Doesn't apply",
  unknown: "Unknown",
};
// summary-line wording when more than one criterion has the verdict ("2 don't apply")
const VERDICT_PLURALS = { applies: "apply", does_not_apply: "don't apply" };
// verdicts that need the coordinator's attention sort first
const VERDICT_ORDER = { not_met: 0, applies: 0, unknown: 1, met: 2, does_not_apply: 2 };

// one of the top 3 trials from the final check (match.tried[]): decision + coordinator reasoning,
// and every criterion's verdict. inclusion = this trial's criteria[] from result.trials (step 3)
function TrialCard({ trial, rank, chosen, inclusion }) {
  // open by default. clicking the header band (w the caret) toggles; when collapsed, clicking
  // anywhere on the card expands it. the title link still just opens clinicaltrials.gov
  const [open, setOpen] = useState(true);
  const expandFromCard = (e) => { if (!open && !e.target.closest("a")) setOpen(true); };
  return (
    <section className={`card trial${chosen ? " chosen" : ""}${open ? "" : " collapsed"}`} onClick={expandFromCard}>
      <h2 className="trial-band" onClick={(e) => { e.stopPropagation(); setOpen(!open); }}>
        #{rank}{chosen && <span className="best-label">★ Best match</span>}
        <button className="caret" aria-expanded={open} aria-label={open ? "Collapse trial" : "Expand trial"}>▾</button>
      </h2>
      <div className="card-body">
        <div className="trial-head">
          <div>
            <a className="trial-title" href={`https://clinicaltrials.gov/study/${trial.nct_id}`} target="_blank" rel="noreferrer">
              {trial.brief_title}
            </a>
            <p className="muted">{trial.nct_id}</p>
          </div>
          <span className={`badge ${trial.decision}`}>{DECISION_LABELS[trial.decision] ?? trial.decision}</span>
        </div>
        <Collapse open={open}>
            {trial.reviewed && (
              <p className="muted review-note">Status updated from the coordinator's review answers; the reasoning below is the model's original.</p>
            )}
            <p className="reasoning">{trial.clinical_reasoning}</p>
            <CriteriaList title="Inclusion criteria" criteria={inclusion} />
            <CriteriaList title="Exclusion criteria" criteria={trial.exclusion_criteria} />
        </Collapse>
      </div>
    </section>
  );
}

// collapsible list of criteria w their verdicts and reasons; the summary line counts each verdict
function CriteriaList({ title, criteria }) {
  if (criteria.length === 0) return null;
  const sorted = [...criteria].sort((a, b) => VERDICT_ORDER[a.verdict] - VERDICT_ORDER[b.verdict]);
  const counts = Object.entries(
    criteria.reduce((acc, c) => ({ ...acc, [c.verdict]: (acc[c.verdict] ?? 0) + 1 }), {}),
  ).sort(([a], [b]) => VERDICT_ORDER[a] - VERDICT_ORDER[b]);
  return (
    <details className="criteria">
      <summary>
        {title} ({criteria.length}) · {counts.map(([v, n]) => `${n} ${(n > 1 && VERDICT_PLURALS[v]) || VERDICT_LABELS[v].toLowerCase()}`).join(", ")}
      </summary>
      <ul>
        {sorted.map((c) => (
          <li key={c.criterion_id}>
            <span className={`verdict ${c.verdict}`}>
              <span className="verdict-icon" aria-hidden="true">{VERDICT_ICONS[c.verdict]}</span>
              {VERDICT_LABELS[c.verdict] ?? c.verdict}
            </span>
            <div>
              <p>{c.text}</p>
              <p className="muted">{c.reviewed ? `Set by coordinator. Model said: ${c.reason}` : c.reason}</p>
            </div>
          </li>
        ))}
      </ul>
    </details>
  );
}

function Placeholder({ title, text }) {
  return (
    <>
      <div className="page-head"><h1>{title}</h1></div>
      <section className="card"><div className="card-body"><p className="muted">{text}</p></div></section>
    </>
  );
}
