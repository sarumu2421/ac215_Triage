import { useEffect, useState } from "react";

import { fetchPatients, savePatient } from "./api";
import {
  BLANK_RADIATION, BLANK_SURGERY, BLANK_TREATMENT, BRCA, ECOG, FLAGS, HER2, HISTOLOGY, LABS,
  MENOPAUSAL, METASTATIC_SITES, MUTATIONS, MUTATION_STATUS, PREGNANCY, REASONS, RECEPTOR, SETTINGS,
  SEXES, STAGES, YES_NO, emptyForm, missingFields, requiredErrors, toForm, toPatient,
} from "./patient";

// interface 1: patient profile. form state lives in App so it survives tab switches.
// loadedId / setLoadedId (optional): the loaded patient, kept by App so My profile can open one;
// without them the page keeps it itself. onSubmit(savedPatientId) - the loaded patient's id if it's
// one of the user's saved patients (so its results can be saved under it), else null
export default function PatientProfile({ form, setForm, onSubmit, loadedId: loadedIdProp, setLoadedId: setLoadedIdProp }) {
  const [errors, setErrors] = useState([]);
  // patient_id of the patient loaded from the dropdown ("" = none / new patient)
  const [ownLoadedId, setOwnLoadedId] = useState("");
  const loadedId = loadedIdProp ?? ownLoadedId;
  const setLoadedId = setLoadedIdProp ?? setOwnLoadedId;
  // from the api's GET /patients: this user's saved patients (mine: true) + the synthetic ones
  const [patients, setPatients] = useState([]);
  const [patientsError, setPatientsError] = useState("");
  // Save patient button: null | { status: "saving" | "saved" | "error", text }
  const [saveState, setSaveState] = useState(null);

  useEffect(() => {
    fetchPatients()
      .then(setPatients)
      .catch((e) => setPatientsError(`Couldn't load patients (${e.message}). Is the api running?`));
  }, []);

  // editing after a save -> the "Saved" note no longer describes the form
  useEffect(() => setSaveState((s) => (s?.status === "saved" ? null : s)), [form]);

  const update = (key, value) => setForm((f) => ({ ...f, [key]: value }));
  const updateIn = (group, key, value) => setForm((f) => ({ ...f, [group]: { ...f[group], [key]: value } }));

  // props for a plain input/select bound to a top-level field
  const bind = (key) => ({ value: form[key], onChange: (e) => update(key, e.target.value) });
  const bindIn = (group, key) => ({ value: form[group][key], onChange: (e) => updateIn(group, key, e.target.value) });

  function loadPatient(id) {
    setLoadedId(id);
    setErrors([]);
    setSaveState(null);
    const p = patients.find((x) => x.patient_id === id);
    // a saved patient's form shows the ID the user typed (label), not the generated U-... id
    setForm(p ? toForm(p.mine ? { ...p, patient_id: p.label ?? "" } : p) : emptyForm());
  }

  // save the form for this user: updates the loaded patient if it's one of theirs, otherwise
  // saves a new one (also when a synthetic patient was loaded and edited - synthetic ones stay as is).
  // saving is separate from Find Candidate Trials, which matches the form without storing it
  async function save() {
    // a Patient ID is only needed to save (it's how the patient shows up under My patients);
    // Find Candidate Trials works without one
    if (!form.patient_id.trim()) {
      setSaveState({ status: "error", text: "Enter a Patient ID to save this patient." });
      // bring the field into view (smooth, see styles.css scroll-behavior), then put the cursor in it
      const field = document.getElementById("patient-id");
      field?.scrollIntoView?.({ block: "center" });
      field?.focus({ preventScroll: true });
      return;
    }
    setSaveState({ status: "saving", text: "Saving…" });
    try {
      const saved = await savePatient(toPatient(form), loadedMine ? loadedId : undefined);
      setPatients((ps) => [saved, ...ps.filter((p) => p.patient_id !== saved.patient_id)]);
      setLoadedId(saved.patient_id);
      setSaveState({ status: "saved", text: `Saved to My patients${saved.label ? ` as ${saved.label}` : ""}` });
    } catch (e) {
      setSaveState({ status: "error", text: `Couldn't save: ${e.message}` });
    }
  }

  function toggleSite(site) {
    const sites = form.metastatic_sites.includes(site)
      ? form.metastatic_sites.filter((s) => s !== site)
      : [...form.metastatic_sites, site];
    update("metastatic_sites", sites);
  }

  function submit(e) {
    e.preventDefault();
    const missingRequired = requiredErrors(form);
    setErrors(missingRequired);
    if (missingRequired.length === 0) onSubmit(loadedMine ? loadedId : null);
  }

  const missing = missingFields(form);
  // live, for the sticky bar - which required fields are still empty right now
  const emptyRequired = requiredErrors(form);
  const loaded = patients.find((p) => p.patient_id === loadedId);
  const loadedMine = Boolean(loaded?.mine);
  const mine = patients.filter((p) => p.mine);
  const synthetic = patients.filter((p) => !p.mine);
  const option = (p, id) => (
    <option key={p.patient_id} value={p.patient_id}>
      {id} · {p.age ?? "?"}{p.sex?.[0]?.toUpperCase()} · stage {p.stage ?? "?"} · HER2 {p.HER2 ?? "?"}
    </option>
  );

  return (
    <form onSubmit={submit} noValidate>
      <div className="page-head">
        <div>
          <h1>{form.patient_id ? `Patient #${form.patient_id}` : "New patient"}</h1>
          <p className="muted">
            Enter what you know. Leave a field blank if it's unknown.
          </p>
        </div>
        <div className="head-actions">
          <select value={loadedId} onChange={(e) => loadPatient(e.target.value)} aria-label="Load synthetic patient">
            <option value="">Load a patient…</option>
            {mine.length > 0 && (
              <optgroup label="My patients">{mine.map((p) => option(p, p.label || "(no ID)"))}</optgroup>
            )}
            <optgroup label="Synthetic patients">{synthetic.map((p) => option(p, p.patient_id))}</optgroup>
          </select>
          <button type="button" className="secondary" onClick={() => loadPatient("")}>Clear</button>
        </div>
      </div>
      {patientsError && <p className="muted">{patientsError}</p>}

      <Card title="Demographics">
        <div className="grid four">
          <Field label="Patient ID"><input id="patient-id" {...bind("patient_id")} placeholder="e.g. S-0142 (needed to save)" /></Field>
          <Field label="Age" required><input type="number" min="0" max="120" {...bind("age")} /></Field>
          <Field label="Sex" required><Select options={SEXES} {...bind("sex")} /></Field>
          <Field label="Menopausal status"><Select options={MENOPAUSAL} {...bind("menopausal_status")} /></Field>
          <Field label="Pregnancy status"><Select options={PREGNANCY} {...bind("pregnancy")} /></Field>
          <Field label="ECOG performance status"><Select options={ECOG} {...bind("ECOG")} /></Field>
        </div>
      </Card>

      <Card title="Diagnosis & tumor biology">
        <div className="grid">
          <Field label="Diagnosis date"><input type="date" {...bind("diagnosis_date")} /></Field>
          <Field label="Histology"><Select options={HISTOLOGY} {...bind("histology")} /></Field>
          <Field label="Stage" required><Select options={STAGES} {...bind("stage")} /></Field>
          <Field label="TNM"><input {...bind("TNM")} placeholder="e.g. cT2N1M1" /></Field>
          <Field label="ER status" required>
            <div className="pair">
              <Select options={RECEPTOR} {...bind("ER_status")} />
              <input {...bind("ER_percent")} placeholder="%" aria-label="ER percent" />
            </div>
          </Field>
          <Field label="PR status" required>
            <div className="pair">
              <Select options={RECEPTOR} {...bind("PR_status")} />
              <input {...bind("PR_percent")} placeholder="%" aria-label="PR percent" />
            </div>
          </Field>
          <Field label="HER2 status" required><Select options={HER2} {...bind("HER2")} /></Field>
          <Field label="Ki-67 (%)"><input type="number" min="0" max="100" {...bind("Ki67")} /></Field>
          <Field label="Germline BRCA1/2"><Select options={BRCA} {...bind("BRCA")} /></Field>
          {MUTATIONS.map((m) => (
            <Field key={m.key} label={`${m.key} mutation`}><Select options={MUTATION_STATUS} {...bindIn("mutations", m.key)} /></Field>
          ))}
          <Field label="PD-L1"><Select options={["positive", "negative"]} {...bind("PDL1")} /></Field>
        </div>
      </Card>

      <Card title="Metastatic disease">
        <div className="checks">
          {METASTATIC_SITES.map((site) => (
            <label key={site} className="check">
              <input type="checkbox" checked={form.metastatic_sites.includes(site)} onChange={() => toggleSite(site)} />
              {site}
            </label>
          ))}
        </div>
        <div className="grid">
          <Field label="Brain / CNS metastases"><Select options={YES_NO} {...bindIn("cns", "present")} /></Field>
          {form.cns.present === "yes" && (
            <>
              <Field label="CNS mets treated"><Select options={YES_NO} {...bindIn("cns", "treated")} /></Field>
              <Field label="CNS mets stable"><Select options={YES_NO} {...bindIn("cns", "stable")} /></Field>
              <Field label="Last brain MRI"><input type="date" {...bindIn("cns", "last_mri")} /></Field>
            </>
          )}
        </div>
      </Card>

      <Card title="Therapy history">
        <h3>Systemic therapy</h3>
        <RowTable
          rows={form.treatments}
          onChange={(rows) => update("treatments", rows)}
          blank={BLANK_TREATMENT}
          addLabel="Add therapy"
          columns={[
            { key: "drug_or_procedure", label: "Medication / regimen", wide: true },
            { key: "setting", label: "Setting", options: SETTINGS },
            { key: "line", label: "Line", type: "number", narrow: true },
            { key: "start_date", label: "Start", type: "date" },
            { key: "end_date", label: "End", type: "date" },
            { key: "reason_stopped", label: "Status", options: REASONS },
          ]}
        />
        <h3>Surgery</h3>
        <RowTable
          rows={form.surgeries}
          onChange={(rows) => update("surgeries", rows)}
          blank={BLANK_SURGERY}
          addLabel="Add surgery"
          columns={[
            { key: "procedure", label: "Procedure", wide: true },
            { key: "date", label: "Date", type: "date" },
          ]}
        />
        <h3>Radiation</h3>
        <RowTable
          rows={form.radiation}
          onChange={(rows) => update("radiation", rows)}
          blank={BLANK_RADIATION}
          addLabel="Add radiation"
          columns={[
            { key: "site", label: "Site" },
            { key: "start_date", label: "Start", type: "date" },
            { key: "end_date", label: "End", type: "date" },
            { key: "purpose", label: "Purpose", wide: true },
          ]}
        />
      </Card>

      <div className="two-col">
        <Card title="Labs & key values">
          <div className="grid tight">
            <Field label="Labs drawn on"><input type="date" {...bind("labs_date")} /></Field>
            {LABS.map((l) => (
              <Field key={l.key} label={`${l.label} (${l.unit})`}>
                <input type="number" step="any" min="0" {...bindIn("labs", l.key)} />
              </Field>
            ))}
            <Field label="LVEF (%)"><input type="number" min="0" max="100" {...bind("LVEF")} /></Field>
          </div>
        </Card>

        <Card title="Relevant flags">
          <div className="checks column">
            {FLAGS.map((f) => (
              <label key={f.key} className="check">
                <input type="checkbox" checked={form.flags[f.key]} onChange={(e) => updateIn("flags", f.key, e.target.checked)} />
                {f.label}
              </label>
            ))}
          </div>
          <Field label="Other comorbidities (one per line)"><textarea rows="4" {...bind("comorbidities")} /></Field>
          <Field label="Current medications (one per line)"><textarea rows="4" {...bind("current_medications")} /></Field>
        </Card>
      </div>

      <div className="form-foot">
        <div>
          {errors.length > 0 && <p className="error">Required to search: {errors.join(", ")}</p>}
          {missing.length > 0 && (
            <p className="muted">
              Unknown ({missing.length}): {missing.join(", ")}. Criteria that need these will be marked Needs Review.
            </p>
          )}
        </div>
      </div>
      {/* sticky: stays pinned to the bottom of the window while scrolling the form.
          its own bar (not inside form-foot) because sticky only works within its parent */}
      <div className="sticky-submit">
        {emptyRequired.length > 0
          ? <span className="error">{emptyRequired.length} required {emptyRequired.length === 1 ? "field" : "fields"} empty: {emptyRequired.join(", ")}</span>
          : <span className="muted">All required fields filled</span>}
        <span className="submit-buttons">
          {saveState && (
            <span className={saveState.status === "error" ? "error" : "muted"} role="status">{saveState.text}</span>
          )}
          <button type="button" className="secondary" onClick={save} disabled={saveState?.status === "saving"}>
            {loadedMine ? "Save changes" : "Save patient"}
          </button>
          <button type="submit" className="primary">Find Candidate Trials →</button>
        </span>
      </div>
    </form>
  );
}

function Card({ title, children }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      <div className="card-body">{children}</div>
    </section>
  );
}

function Field({ label, required, children }) {
  return (
    <label className="field">
      <span className="field-label">{label}{required && <span className="req"> *</span>}</span>
      {children}
    </label>
  );
}

// blank option = unknown, so every select can be left unanswered
function Select({ options, value, onChange, ...rest }) {
  return (
    <select value={value} onChange={onChange} {...rest}>
      <option value="">Unknown</option>
      {options.map((o) => <option key={o} value={o}>{o}</option>)}
    </select>
  );
}

function RowTable({ columns, rows, onChange, blank, addLabel }) {
  const edit = (i, key, value) => onChange(rows.map((r, j) => (j === i ? { ...r, [key]: value } : r)));

  return (
    <div className="row-table">
      {rows.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                {columns.map((c) => <th key={c.key}>{c.label}</th>)}
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  {columns.map((c) => (
                    <td key={c.key} className={c.wide ? "wide" : c.narrow ? "narrow" : ""}>
                      {c.options
                        ? <Select options={c.options} value={r[c.key]} onChange={(e) => edit(i, c.key, e.target.value)} aria-label={c.label} />
                        : <input type={c.type || "text"} value={r[c.key]} onChange={(e) => edit(i, c.key, e.target.value)} aria-label={c.label} />}
                    </td>
                  ))}
                  <td>
                    <button type="button" className="link" onClick={() => onChange(rows.filter((_, j) => j !== i))}>Remove</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <button type="button" className="secondary small" onClick={() => onChange([...rows, { ...blank }])}>+ {addLabel}</button>
    </div>
  );
}
