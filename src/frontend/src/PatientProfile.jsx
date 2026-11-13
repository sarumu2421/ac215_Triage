import { useEffect, useState } from "react";

import {
  BLANK_RADIATION, BLANK_SURGERY, BLANK_TREATMENT, BRCA, ECOG, FLAGS, HER2, HISTOLOGY, LABS,
  MENOPAUSAL, METASTATIC_SITES, MUTATIONS, MUTATION_STATUS, PREGNANCY, REASONS, RECEPTOR, SETTINGS,
  SEXES, STAGES, YES_NO, emptyForm, missingFields, requiredErrors, toForm,
} from "./patient";

// interface 1: patient profile. form state lives in App so it survives tab switches
export default function PatientProfile({ form, setForm, onSubmit }) {
  const [errors, setErrors] = useState([]);
  const [loadedId, setLoadedId] = useState("");
  // synthetic patients from the patients table in cloud sql (via the api's GET /patients)
  const [synthetic, setSynthetic] = useState([]);
  const [patientsError, setPatientsError] = useState("");

  useEffect(() => {
    fetch("/api/patients")
      .then((r) => {
        if (!r.ok) throw new Error(`api returned ${r.status}`);
        return r.json();
      })
      .then(setSynthetic)
      .catch((e) => setPatientsError(`Couldn't load synthetic patients (${e.message}). Is the api running?`));
  }, []);

  const update = (key, value) => setForm((f) => ({ ...f, [key]: value }));
  const updateIn = (group, key, value) => setForm((f) => ({ ...f, [group]: { ...f[group], [key]: value } }));

  // props for a plain input/select bound to a top-level field
  const bind = (key) => ({ value: form[key], onChange: (e) => update(key, e.target.value) });
  const bindIn = (group, key) => ({ value: form[group][key], onChange: (e) => updateIn(group, key, e.target.value) });

  function loadSynthetic(id) {
    setLoadedId(id);
    setErrors([]);
    setForm(id ? toForm(synthetic.find((p) => p.patient_id === id)) : emptyForm());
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
    if (missingRequired.length === 0) onSubmit();
  }

  const missing = missingFields(form);
  // live, for the sticky bar - which required fields are still empty right now
  const emptyRequired = requiredErrors(form);
  const loaded = synthetic.find((p) => p.patient_id === loadedId);

  return (
    <form onSubmit={submit} noValidate>
      <div className="page-head">
        <div>
          <h1>{form.patient_id ? `Patient #${form.patient_id}` : "New patient"}</h1>
          <p className="muted">
            Enter what you know. Leave a field blank if it's unknown; criteria that depend on it go to the review queue.
          </p>
        </div>
        <div className="head-actions">
          <select value={loadedId} onChange={(e) => loadSynthetic(e.target.value)} aria-label="Load synthetic patient">
            <option value="">Load synthetic patient…</option>
            {synthetic.map((p) => (
              <option key={p.patient_id} value={p.patient_id}>
                {p.patient_id} · {p.age}{p.sex?.[0]?.toUpperCase()} · stage {p.stage} · HER2 {p.HER2}
              </option>
            ))}
          </select>
          <button type="button" className="secondary" onClick={() => loadSynthetic("")}>Clear</button>
        </div>
      </div>
      {patientsError && <p className="muted">{patientsError}</p>}
      {loaded && <p className="summary">{loaded.one_line_summary}</p>}

      <Card title="Demographics">
        <div className="grid four">
          <Field label="Patient ID"><input {...bind("patient_id")} placeholder="e.g. S-0142" /></Field>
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
        <button type="submit" className="primary">Find Candidate Trials →</button>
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
