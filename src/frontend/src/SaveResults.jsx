import { useState } from "react";

import { savePatient, saveResults, updateSavedResults } from "./api";

// "Save results" on Candidate Trials: keeps this patient's match result (+ review queue answers) on the
// user's profile. results belong to one of the user's saved patients, so if the matched patient isn't
// saved yet it asks for a Patient ID and saves the patient first. once saved, the button shows
// "Saved ✓". after that, Review Queue answers update the saved copy automatically (App.jsx); the
// button only says "Update saved results" if that automatic update failed, as a manual retry.
//   patient / result / answers = what's on screen; savedPatientId = the saved patient it was matched
//   from (null if none); saved = { id, answers } of the saved copy (null if not saved);
//   onSaved(savedResult) = the saved result from the api
export default function SaveResults({ patient, result, answers, savedPatientId, saved, onSaved }) {
  const [state, setState] = useState(null); // null | { status: "saving" | "error", text }
  const [asking, setAsking] = useState(false); // the "save the patient first" form is open
  const [label, setLabel] = useState(patient.patient_id ?? "");
  // a patient saved from the form below - so a retry after a failed results save doesn't save it twice
  const [newPatientId, setNewPatientId] = useState(null);
  const patientId = savedPatientId ?? newPatientId;

  const changed = saved && JSON.stringify(answers) !== JSON.stringify(saved.answers);

  async function save(patientId) {
    setState({ status: "saving", text: "Saving…" });
    try {
      const out = saved
        ? await updateSavedResults(saved.id, answers)
        : await saveResults(patientId, patient, result, answers);
      setState(null);
      setAsking(false);
      onSaved(out);
    } catch (e) {
      setState({ status: "error", text: `Couldn't save: ${e.message}` });
    }
  }

  function click() {
    if (saved || patientId) save(patientId);
    else setAsking(true);
  }

  // save the patient under the typed Patient ID, then the results under that patient
  async function savePatientThenResults(e) {
    e.preventDefault();
    if (!label.trim()) {
      setState({ status: "error", text: "Enter a Patient ID to save this patient." });
      return;
    }
    setState({ status: "saving", text: "Saving…" });
    try {
      let pid = newPatientId;
      if (!pid) {
        pid = (await savePatient({ ...patient, patient_id: label.trim() })).patient_id;
        setNewPatientId(pid);
      }
      await save(pid);
    } catch (err) {
      setState({ status: "error", text: `Couldn't save: ${err.message}` });
    }
  }

  const busy = state?.status === "saving";
  return (
    <div className="save-results">
      <button type="button" className="secondary" onClick={click} disabled={busy || (saved && !changed)}>
        {saved ? (changed ? "Update saved results" : "Saved ✓") : "Save results"}
      </button>
      {asking && (
        <form className="save-ask card" onSubmit={savePatientThenResults}>
          <div className="card-body">
            <p>This patient isn't saved yet. Results are kept with a saved patient, so save the patient first.</p>
            <label className="field">
              <span className="field-label">Patient ID</span>
              <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. S-0142" />
            </label>
            <div className="save-ask-buttons">
              <button type="button" className="secondary small" onClick={() => { setAsking(false); setState(null); }}>
                Cancel
              </button>
              <button type="submit" className="primary small" disabled={busy}>Save patient & results</button>
            </div>
          </div>
        </form>
      )}
      {state && (
        <p className={state.status === "error" ? "error" : "muted"} role="status">{state.text}</p>
      )}
    </div>
  );
}
