import { useEffect, useState } from "react";

import { fetchPatients, fetchSavedResults } from "./api";
import Collapse from "./Collapse.jsx";
import { DECISION_LABELS, applyReviews } from "./review";

// "My Profile" (from the account menu): the user's saved results and saved patients.
//   onOpenResult(savedResult) = show it on Candidate Trials (no new matching run)
//   onOpenPatient(patient) = load it into Patient Profile
export default function Profile({ user, onOpenResult, onOpenPatient }) {
  const [results, setResults] = useState(null); // null = loading
  const [patients, setPatients] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    Promise.all([fetchSavedResults(), fetchPatients()])
      .then(([r, p]) => { setResults(r); setPatients(p.filter((x) => x.mine)); })
      .catch((e) => setError(`Couldn't load your profile (${e.message}).`));
  }, []);

  const countFor = (patientId) => (results ?? []).filter((r) => r.patient_id === patientId).length;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>My Profile</h1>
          {user?.email && <p className="muted">{user.email}</p>}
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      {!error && results === null && <p className="muted">Loading…</p>}

      {results && (
        <CollapsibleCard title={`Saved results (${results.length})`} label="saved results">
          <div className="card-body">
            {results.length === 0 && (
              <p className="muted">No saved results yet. Run a match, then click Save results on Candidate Trials.</p>
            )}
            {results.map((r) => <SavedResultRow key={r.match_id} saved={r} onOpen={() => onOpenResult(r)} />)}
          </div>
        </CollapsibleCard>
      )}

      {patients && (
        <CollapsibleCard title={`My Saved Patients (${patients.length})`} label="my saved patients">
          <div className="card-body">
            {patients.length === 0 && (
              <p className="muted">No saved patients yet. Fill in Patient Profile and click Save patient.</p>
            )}
            {patients.map((p) => (
              <div key={p.patient_id} className="saved-row">
                <div className="saved-main">
                  <span className="saved-title">{p.label || "(no ID)"}</span>
                  <p className="muted">
                    {summary(p)} · {countFor(p.patient_id)} saved {countFor(p.patient_id) === 1 ? "result" : "results"}
                  </p>
                </div>
                <button type="button" className="secondary small" onClick={() => onOpenPatient(p)}>Open patient</button>
              </div>
            ))}
          </div>
        </CollapsibleCard>
      )}
    </>
  );
}

// a card whose header band (w a caret on the right) opens / closes it, like the trial cards. open at
// first; label = what the caret's screen-reader name says it collapses ("Collapse saved results")
function CollapsibleCard({ title, label, children }) {
  const [open, setOpen] = useState(true);
  return (
    <section className={open ? "card" : "card collapsed"}>
      <h2 className="trial-band" onClick={() => setOpen(!open)}>
        {title}
        <button type="button" className="caret" aria-expanded={open}
          aria-label={`${open ? "Collapse" : "Expand"} ${label}`}>▾</button>
      </h2>
      <Collapse open={open}>{children}</Collapse>
    </section>
  );
}

// one saved result: the patient, when it was saved, and the top trials' statuses w the review
// queue answers applied (so they match what Candidate Trials shows when reopened)
function SavedResultRow({ saved, onOpen }) {
  const reviewed = applyReviews(saved.result, saved.answers);
  const { match } = reviewed;
  const best = match.tried.find((t) => t.nct_id === match.nct_id);
  return (
    <div className="saved-row">
      <div className="saved-main">
        <span className="saved-title">{saved.label || "(no ID)"}</span>
        <p className="muted">{summary(saved.patient)} · saved {new Date(saved.updated_at).toLocaleDateString()}</p>
        <p className="saved-best">
          {match.decision === "no_match" ? "No matching trial" : <>★ {best?.brief_title ?? match.brief_title}</>}
        </p>
        <div className="saved-badges">
          {match.tried.map((t, i) => (
            <span key={t.nct_id} className={`badge ${t.decision}`} title={t.brief_title}>
              #{i + 1} {DECISION_LABELS[t.decision] ?? t.decision}
            </span>
          ))}
        </div>
      </div>
      <button type="button" className="primary small" onClick={onOpen}>Open results →</button>
    </div>
  );
}

// "55F · stage IV · HER2 positive" from a patient record (fields may be missing)
function summary(p) {
  const sex = p.sex?.[0]?.toUpperCase() ?? "";
  return `${p.age ?? "?"}${sex} · stage ${p.stage ?? "?"} · HER2 ${p.HER2 ?? "?"}`;
}
