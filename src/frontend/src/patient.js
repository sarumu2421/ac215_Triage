// form state <-> patient json. output uses the same shape as
// data/patients/chatgpt_patients.json, so a hand-entered patient and a synthetic one
// look identical to the matcher. blank field = unknown -> null in the json, which
// matching should treat as "needs review", not as a pass or fail

export const SEXES = ["female", "male"];
export const MENOPAUSAL = ["premenopausal", "perimenopausal", "postmenopausal", "not applicable"];
export const PREGNANCY = ["not pregnant", "pregnant", "not applicable"];
export const ECOG = ["0", "1", "2", "3", "4"];
export const HISTOLOGY = ["invasive ductal carcinoma", "invasive lobular carcinoma", "other"];
export const STAGES = ["0", "I", "IA", "IB", "II", "IIA", "IIB", "III", "IIIA", "IIIB", "IIIC", "IV"];
export const RECEPTOR = ["positive", "low", "negative"];
export const HER2 = ["positive", "low", "negative"];
export const BRCA = ["negative", "positive (BRCA1)", "positive (BRCA2)", "not tested"];
export const MUTATION_STATUS = ["detected", "not detected"];
export const YES_NO = ["yes", "no"];
export const SETTINGS = ["neoadjuvant", "adjuvant", "metastatic"];
export const REASONS = ["completed", "progression", "toxicity", "ongoing"];

export const METASTATIC_SITES = [
  "bone", "liver", "lung", "brain/CNS", "lymph nodes", "pleura", "peritoneum", "skin/chest wall",
];

// tumor mutations that breast cancer trials commonly select on. the synthetic
// patients only mention these inside comorbidities ("PIK3CA-mutated tumor"),
// so loading one detects them by keyword
export const MUTATIONS = [
  { key: "PIK3CA", match: /PIK3CA/i },
  { key: "ESR1", match: /ESR1/i },
  { key: "AKT1/PTEN", match: /AKT1|PTEN/i },
];

// common exclusion conditions, as checkboxes so matching doesn't have to dig
// through free text. `match` pre-checks them from a synthetic patient's comorbidities
export const FLAGS = [
  { key: "active_infection", label: "Active or uncontrolled infection", match: /active .*infection|uncontrolled .*infection|sepsis/i },
  { key: "hiv", label: "HIV", match: /\bHIV\b/ },
  { key: "hepatitis", label: "Hepatitis B or C", match: /hepatitis [BC]/i },
  { key: "cardiac", label: "Significant cardiac disease (heart failure, recent MI, arrhythmia)", match: /heart failure|myocardial|cardiomyopathy|atrial fibrillation|arrhythmia/i },
  { key: "ild", label: "Interstitial lung disease / pneumonitis", match: /interstitial|pneumonitis|\bILD\b/i },
  { key: "neuropathy", label: "Peripheral neuropathy grade 2 or higher", match: /neuropathy.*grade [2-4]|grade [2-4].*neuropathy/i },
  { key: "other_cancer", label: "Other cancer within the last 5 years", match: /(cancer|carcinoma|lymphoma|melanoma|leukemia).*\b20[2-9]\d\b/i },
  { key: "autoimmune", label: "Active autoimmune disease", match: /lupus|rheumatoid|crohn|ulcerative colitis|autoimmune/i },
];

export const LABS = [
  { key: "ANC", label: "ANC", unit: "×10⁹/L", json: "ANC_x10_9_per_L" },
  { key: "platelets", label: "Platelets", unit: "×10⁹/L", json: "platelets_x10_9_per_L" },
  { key: "hemoglobin", label: "Hemoglobin", unit: "g/dL", json: "hemoglobin_g_per_dL" },
  { key: "creatinine", label: "Creatinine", unit: "mg/dL", json: "creatinine_mg_per_dL" },
  { key: "CrCl", label: "Creatinine clearance", unit: "mL/min", json: "creatinine_clearance_mL_per_min" },
  { key: "bilirubin", label: "Total bilirubin", unit: "mg/dL", json: "total_bilirubin_mg_per_dL" },
  { key: "AST", label: "AST", unit: "U/L", json: "AST_U_per_L" },
  { key: "ALT", label: "ALT", unit: "U/L", json: "ALT_U_per_L" },
];

export const BLANK_TREATMENT = { drug_or_procedure: "", setting: "", line: "", start_date: "", end_date: "", reason_stopped: "" };
export const BLANK_SURGERY = { procedure: "", date: "" };
export const BLANK_RADIATION = { site: "", start_date: "", end_date: "", purpose: "" };

export function emptyForm() {
  return {
    patient_id: "",
    age: "", sex: "", menopausal_status: "", pregnancy: "", ECOG: "",
    diagnosis_date: "", histology: "", stage: "", TNM: "",
    ER_status: "", ER_percent: "", PR_status: "", PR_percent: "", HER2: "", Ki67: "", BRCA: "",
    mutations: Object.fromEntries(MUTATIONS.map((m) => [m.key, ""])),
    PDL1: "",
    metastatic_sites: [],
    cns: { present: "", treated: "", stable: "", last_mri: "" },
    treatments: [],
    surgeries: [],
    radiation: [],
    labs_date: "",
    labs: Object.fromEntries(LABS.map((l) => [l.key, ""])),
    LVEF: "",
    flags: Object.fromEntries(FLAGS.map((f) => [f.key, false])),
    comorbidities: "",
    current_medications: "",
  };
}

// ---------- synthetic patient json -> form ----------

const str = (v) => (v === null || v === undefined ? "" : String(v));
const yesNo = (v) => (v === true ? "yes" : v === false ? "no" : "");

function parseReceptor(s) {
  // "positive (90%)", "negative (<1%)", "low (5%)" -> status + percent text
  const text = str(s);
  const status = RECEPTOR.find((r) => text.toLowerCase().startsWith(r)) || "";
  const pct = text.match(/(<?\s*\d+(?:\.\d+)?)\s*%/);
  return [status, pct ? pct[1].replace(/\s/g, "") : ""];
}

function parseBrca(s) {
  const text = str(s);
  if (/BRCA1/i.test(text)) return "positive (BRCA1)";
  if (/BRCA2/i.test(text)) return "positive (BRCA2)";
  return BRCA.includes(text) ? text : "";
}

function parsePregnancy(s) {
  const text = str(s).toLowerCase();
  if (/\bpregnant at|currently pregnant/.test(text)) return "pregnant";
  if (/negative/.test(text)) return "not pregnant";
  if (/not applicable/.test(text)) return "not applicable";
  return "";
}

export function toForm(p) {
  const [ER_status, ER_percent] = parseReceptor(p.ER);
  const [PR_status, PR_percent] = parseReceptor(p.PR);
  const comorbidities = (p.comorbidities || []).filter((c) => c !== "none");
  const comorbidText = comorbidities.join("\n");
  const cns = p.brain_CNS_metastases || {};
  const labs = p.recent_labs || {};

  return {
    ...emptyForm(),
    patient_id: str(p.patient_id),
    age: str(p.age),
    sex: str(p.sex),
    menopausal_status: str(p.menopausal_status),
    pregnancy: parsePregnancy(p.pregnancy_contraception_status),
    ECOG: str(p.ECOG_performance_status),
    diagnosis_date: str(p.diagnosis_date),
    histology: HISTOLOGY.includes(p.histology) ? p.histology : p.histology ? "other" : "",
    stage: str(p.stage),
    TNM: str(p.TNM),
    ER_status, ER_percent, PR_status, PR_percent,
    HER2: str(p.HER2),
    Ki67: str(p["Ki-67_percent"]),
    BRCA: parseBrca(p.germline_BRCA1_2_status),
    mutations: Object.fromEntries(MUTATIONS.map((m) => [m.key, m.match.test(comorbidText) ? "detected" : ""])),
    metastatic_sites: (p.metastatic_sites || []).map((s) => s.site),
    cns: {
      present: yesNo(cns.present),
      treated: cns.present ? yesNo(cns.treated) : "",
      stable: cns.present ? yesNo(cns.stable) : "",
      last_mri: str(cns.last_brain_MRI_date),
    },
    treatments: (p.treatment_history || []).map((t) => ({
      drug_or_procedure: str(t.drug_or_procedure),
      setting: str(t.setting),
      line: str(t.line),
      start_date: str(t.start_date),
      end_date: str(t.end_date),
      reason_stopped: t.end_date ? str(t.reason_stopped) : "ongoing",
    })),
    surgeries: (p.surgeries || []).map((s) => ({ procedure: str(s.procedure), date: str(s.date) })),
    radiation: (p.radiation || []).map((r) => ({
      site: str(r.site), start_date: str(r.start_date), end_date: str(r.end_date), purpose: str(r.purpose),
    })),
    labs_date: str(labs.date),
    labs: Object.fromEntries(LABS.map((l) => [l.key, str(labs[l.json])])),
    LVEF: str(p.LVEF_percent),
    flags: Object.fromEntries(FLAGS.map((f) => [f.key, f.match.test(comorbidText)])),
    comorbidities: comorbidText,
    current_medications: (p.current_medications || []).join("\n"),
  };
}

// ---------- form -> patient json ----------

const orNull = (v) => (v === "" ? null : v);
const num = (v) => (v === "" || Number.isNaN(Number(v)) ? null : Number(v));
const bool = (v) => (v === "yes" ? true : v === "no" ? false : null);
const lines = (s) => s.split("\n").map((l) => l.trim()).filter(Boolean);

function receptor(status, percent) {
  if (!status) return null;
  const pct = percent.replace(/%/g, "").trim();
  return pct ? `${status} (${pct}%)` : status;
}

export function toPatient(form) {
  return {
    patient_id: orNull(form.patient_id),
    age: num(form.age),
    sex: orNull(form.sex),
    diagnosis_date: orNull(form.diagnosis_date),
    histology: orNull(form.histology),
    stage: orNull(form.stage),
    TNM: orNull(form.TNM),
    ER: receptor(form.ER_status, form.ER_percent),
    PR: receptor(form.PR_status, form.PR_percent),
    HER2: orNull(form.HER2),
    "Ki-67_percent": num(form.Ki67),
    germline_BRCA1_2_status: orNull(form.BRCA),
    // not in the synthetic schema - structured versions of things it only has as free text
    tumor_genomics: {
      ...Object.fromEntries(MUTATIONS.map((m) => [m.key, orNull(form.mutations[m.key])])),
      "PD-L1": orNull(form.PDL1),
    },
    metastatic_sites: form.metastatic_sites.map((site) => ({ site, details: null })),
    brain_CNS_metastases: {
      present: bool(form.cns.present),
      treated: form.cns.present === "yes" ? bool(form.cns.treated) : null,
      stable: form.cns.present === "yes" ? bool(form.cns.stable) : null,
      last_brain_MRI_date: orNull(form.cns.last_mri),
    },
    menopausal_status: orNull(form.menopausal_status),
    ECOG_performance_status: num(form.ECOG),
    treatment_history: form.treatments.map((t) => ({
      drug_or_procedure: t.drug_or_procedure,
      setting: orNull(t.setting),
      line: num(t.line),
      start_date: orNull(t.start_date),
      end_date: orNull(t.end_date),
      reason_stopped: t.reason_stopped === "ongoing" ? null : orNull(t.reason_stopped),
    })),
    surgeries: form.surgeries.map((s) => ({ procedure: s.procedure, date: orNull(s.date) })),
    radiation: form.radiation.map((r) => ({
      site: r.site, start_date: orNull(r.start_date), end_date: orNull(r.end_date), purpose: orNull(r.purpose),
    })),
    recent_labs: {
      date: orNull(form.labs_date),
      ...Object.fromEntries(LABS.map((l) => [l.json, num(form.labs[l.key])])),
    },
    LVEF_percent: num(form.LVEF),
    flags: { ...form.flags },
    comorbidities: lines(form.comorbidities),
    current_medications: lines(form.current_medications),
    pregnancy_contraception_status: orNull(form.pregnancy),
    missing_fields: missingFields(form),
  };
}

// ---------- validation ----------

// the minimum needed to pull candidate trials at all (condition + subtype)
export function requiredErrors(form) {
  const errors = [];
  if (!form.age) errors.push("Age");
  if (!form.sex) errors.push("Sex");
  if (!form.stage) errors.push("Stage");
  if (!form.ER_status) errors.push("ER status");
  if (!form.PR_status) errors.push("PR status");
  if (!form.HER2) errors.push("HER2 status");
  return errors;
}

// fields trials often check that were left blank - not blocking, but any
// criterion that depends on one should land in the review queue
export function missingFields(form) {
  const checks = [
    ["menopausal status", form.menopausal_status],
    ["ECOG performance status", form.ECOG],
    ["germline BRCA1/2 status", form.BRCA],
    ["brain/CNS metastases", form.cns.present],
    ["labs date", form.labs_date],
    ...LABS.map((l) => [l.label, form.labs[l.key]]),
  ];
  if (form.HER2 === "positive") checks.push(["LVEF", form.LVEF]);
  if (form.sex === "female" && form.menopausal_status === "premenopausal") checks.push(["pregnancy status", form.pregnancy]);
  return checks.filter(([, v]) => v === "").map(([name]) => name);
}

// one-line patient summary for page headers: "Patient #P005 · 72F · stage IV · ER positive (100%), ..."
export function patientLine(p) {
  const id = p.patient_id ? `#${p.patient_id}` : "(no ID)";
  return `Patient ${id} · ${p.age}${p.sex?.[0]?.toUpperCase() ?? ""} · stage ${p.stage} · `
    + `ER ${p.ER ?? "?"}, PR ${p.PR ?? "?"}, HER2 ${p.HER2 ?? "?"}`;
}
