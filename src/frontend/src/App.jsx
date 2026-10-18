import { useRef, useState } from "react";

import { fetchMatch } from "./api";
import PatientProfile from "./PatientProfile.jsx";
import { emptyForm, toPatient } from "./patient";

const TABS = ["Patient Profile", "Candidate Trials", "Review Queue"];

export default function App() {
  const [tab, setTab] = useState(TABS[0]);
  const [form, setForm] = useState(emptyForm);
  // patient json as of the last "Find Candidate Trials" click - what matching will receive
  const [submitted, setSubmitted] = useState(null);
  // matching (POST /patients/match) for the submitted patient - takes ~25-90s
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  // id of the latest request, so a slow older response can't overwrite a newer one
  const latestRequest = useRef(0);

  async function findTrials() {
    const patient = toPatient(form);
    const requestId = ++latestRequest.current;
    setSubmitted(patient);
    setResult(null);
    setError(null);
    setLoading(true);
    setTab("Candidate Trials");
    window.scrollTo(0, 0);
    try {
      const data = await fetchMatch(patient);
      if (requestId === latestRequest.current) setResult(data);
    } catch (e) {
      if (requestId === latestRequest.current) setError(e.message);
    } finally {
      if (requestId === latestRequest.current) setLoading(false);
    }
  }

  return (
    <>
      <header className="topbar">
        <span className="brand">Triage</span>
        <nav>
          {TABS.map((t) => (
            <button key={t} className={t === tab ? "tab active" : "tab"} onClick={() => setTab(t)}>{t}</button>
          ))}
        </nav>
      </header>
      <main>
        {tab === "Patient Profile" && <PatientProfile form={form} setForm={setForm} onSubmit={findTrials} />}
        {tab === "Candidate Trials" && (
          <CandidateTrials patient={submitted} result={result} loading={loading} error={error}
            onEdit={() => setTab("Patient Profile")} />
        )}
        {tab === "Review Queue" && <Placeholder title="Review Queue" text="Criteria the model couldn't resolve will show up here for a coordinator to confirm or correct." />}
      </main>
    </>
  );
}

// result of matching the submitted patient: the top 3 trials from the final check, best match highlighted
function CandidateTrials({ patient, result, loading, error, onEdit }) {
  if (!patient) {
    return <Placeholder title="Candidate Trials" text="Fill in a patient profile and click Find Candidate Trials." />;
  }
  const subtype = `ER ${patient.ER ?? "?"}, PR ${patient.PR ?? "?"}, HER2 ${patient.HER2 ?? "?"}`;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Candidate Trials</h1>
          <p className="muted">
            Patient {patient.patient_id ? `#${patient.patient_id}` : "(no ID)"} · {patient.age}
            {patient.sex?.[0]?.toUpperCase()} · stage {patient.stage} · {subtype}
          </p>
        </div>
        <button className="secondary" onClick={onEdit}>Edit patient</button>
      </div>
      {loading && (
        <section className="card">
          <div className="card-body">
            <p className="muted">Matching against trials… this usually takes 25–90 seconds.</p>
          </div>
        </section>
      )}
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

// the rest of the ranked candidates (result.trials[], up to 10 in all). only their inclusion
// criteria were checked - the final check w exclusion criteria ran on the top 3 alone
function OtherCandidates({ result }) {
  const confirmed = new Set(result.match.tried.map((t) => t.nct_id));
  const others = result.trials.filter((t) => !confirmed.has(t.nct_id));
  if (others.length === 0) return null;
  return (
    <section className="card">
      <h2>Other candidate trials</h2>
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
    </section>
  );
}

const DECISION_LABELS = {
  confirmed: "Confirmed",
  needs_review: "Needs review",
  not_confirmed: "Not a match",
};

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
  return (
    <section className={chosen ? "card trial chosen" : "card trial"}>
      <h2>#{rank}{chosen && <span className="best-label">★ Best match</span>}</h2>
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
        <p className="reasoning">{trial.clinical_reasoning}</p>
        <CriteriaList title="Inclusion criteria" criteria={inclusion} />
        <CriteriaList title="Exclusion criteria" criteria={trial.exclusion_criteria} />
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
            <span className={`verdict ${c.verdict}`}>{VERDICT_LABELS[c.verdict] ?? c.verdict}</span>
            <div>
              <p>{c.text}</p>
              <p className="muted">{c.reason}</p>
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
