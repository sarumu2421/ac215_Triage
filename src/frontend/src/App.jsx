import { useState } from "react";

import PatientProfile from "./PatientProfile.jsx";
import { emptyForm, toPatient } from "./patient";

const TABS = ["Patient Profile", "Candidate Trials", "Review Queue"];

export default function App() {
  const [tab, setTab] = useState(TABS[0]);
  const [form, setForm] = useState(emptyForm);
  // patient json as of the last "Find Candidate Trials" click - what matching will receive
  const [submitted, setSubmitted] = useState(null);

  function findTrials() {
    // TODO (frontend): call fetchMatch(toPatient(form)) from ./api.js here (POST /patients/match)
    // and show match.patient_explanation + the ranked trials on the Candidate Trials tab.
    // fetchTopCriteria() is the retrieval step alone (POST /patients/criteria)
    setSubmitted(toPatient(form));
    setTab("Candidate Trials");
    window.scrollTo(0, 0);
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
        {tab === "Candidate Trials" && <CandidateTrials patient={submitted} onEdit={() => setTab("Patient Profile")} />}
        {tab === "Review Queue" && <Placeholder title="Review Queue" text="Criteria the model couldn't resolve will show up here for a coordinator to confirm or correct." />}
      </main>
    </>
  );
}

// placeholder until the matching endpoint exists: shows the patient json that will be sent
function CandidateTrials({ patient, onEdit }) {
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
      <section className="card">
        <h2>Matching not connected yet</h2>
        <div className="card-body">
          <p className="muted">This is the patient record that will be sent to the matcher.</p>
          <pre className="json">{JSON.stringify(patient, null, 2)}</pre>
        </div>
      </section>
    </>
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
