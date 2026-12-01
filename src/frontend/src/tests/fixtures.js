// fake data shared by the tests: a synthetic patient (same shape as GET /patients rows /
// data/patients/chatgpt_patients.json) and match results (same shape as POST /patients/match)

export const SYNTHETIC_PATIENT = {
  patient_id: "P001",
  age: 55,
  sex: "female",
  menopausal_status: "postmenopausal",
  pregnancy_contraception_status: "not applicable (postmenopausal)",
  ECOG_performance_status: 1,
  diagnosis_date: "2021-03-01",
  histology: "invasive ductal carcinoma",
  stage: "IV",
  TNM: "cT2N1M1",
  ER: "positive (90%)",
  PR: "negative (<1%)",
  HER2: "positive",
  "Ki-67_percent": 30,
  germline_BRCA1_2_status: "positive (BRCA2 c.5946delT)",
  metastatic_sites: [{ site: "bone", details: "T8 lesion" }, { site: "liver", details: null }],
  brain_CNS_metastases: { present: true, treated: true, stable: false, last_brain_MRI_date: "2024-01-10" },
  treatment_history: [
    { drug_or_procedure: "AC-T", setting: "adjuvant", line: null, start_date: "2021-05-01", end_date: "2021-11-01", reason_stopped: "completed" },
    { drug_or_procedure: "trastuzumab deruxtecan", setting: "metastatic", line: 2, start_date: "2023-02-01", end_date: null, reason_stopped: null },
  ],
  surgeries: [{ procedure: "left mastectomy", date: "2021-04-15" }],
  radiation: [{ site: "chest wall", start_date: "2021-12-01", end_date: "2022-01-15", purpose: "adjuvant" }],
  recent_labs: {
    date: "2024-02-01",
    ANC_x10_9_per_L: 2.1,
    platelets_x10_9_per_L: 210,
    hemoglobin_g_per_dL: 11.8,
    creatinine_mg_per_dL: 0.9,
    creatinine_clearance_mL_per_min: 85,
    total_bilirubin_mg_per_dL: 0.6,
    AST_U_per_L: 30,
    ALT_U_per_L: 28,
  },
  LVEF_percent: 58,
  comorbidities: ["PIK3CA-mutated tumor", "hypertension", "Hepatitis B (resolved)"],
  current_medications: ["letrozole", "metformin"],
  one_line_summary: "55F, stage IV HER2+ breast cancer on 2nd-line T-DXd",
};

const LONG_TEXT =
  "Patients must have documented HER2-negative disease by local testing on the most recent tumor biopsy "
  + "obtained after progression on prior therapy";

// top 3 trials from the final check:
//   NCT001 = best match, needs review (1 inclusion + 1 exclusion unknown)
//   NCT002 = confirmed, nothing unknown
//   NCT003 = not a match (an inclusion not met), 1 unknown inclusion
// + NCT004, a lower-ranked candidate that only got the inclusion check
export function matchResult() {
  return {
    patient_id: "P001",
    model: "gemini",
    match: {
      nct_id: "NCT001",
      brief_title: "Alpha Trial",
      decision: "needs_review",
      tried: [
        {
          nct_id: "NCT001",
          brief_title: "Alpha Trial",
          decision: "needs_review",
          clinical_reasoning: "Alpha reasoning: HER2+ metastatic, CNS status unclear.",
          exclusion_criteria: [
            { criterion_id: 11, text: "Active hepatitis B infection", verdict: "does_not_apply", reason: "resolved" },
            { criterion_id: 12, text: "Uncontrolled brain metastases", verdict: "unknown", reason: "stability not recorded" },
          ],
        },
        {
          nct_id: "NCT002",
          brief_title: "Beta Trial",
          decision: "confirmed",
          clinical_reasoning: "Beta reasoning.",
          exclusion_criteria: [
            { criterion_id: 21, text: "Pregnancy", verdict: "does_not_apply", reason: "postmenopausal" },
            { criterion_id: 22, text: "Prior T-DXd", verdict: "does_not_apply", reason: "n/a" },
          ],
        },
        {
          nct_id: "NCT003",
          brief_title: "Gamma Trial",
          decision: "not_confirmed",
          clinical_reasoning: "Gamma reasoning.",
          exclusion_criteria: [],
        },
      ],
    },
    trials: [
      {
        nct_id: "NCT001", rank: 1, brief_title: "Alpha Trial",
        criteria: [
          { criterion_id: 1, text: "HER2-positive metastatic breast cancer", verdict: "met", reason: "HER2 positive" },
          { criterion_id: 2, text: "Measurable disease per RECIST 1.1", verdict: "unknown", reason: "no imaging report" },
        ],
      },
      {
        nct_id: "NCT002", rank: 2, brief_title: "Beta Trial",
        criteria: [{ criterion_id: 3, text: "Age 18 or older", verdict: "met", reason: "55" }],
      },
      {
        nct_id: "NCT003", rank: 3, brief_title: "Gamma Trial",
        criteria: [
          { criterion_id: 4, text: LONG_TEXT, verdict: "not_met", reason: "HER2 positive" },
          { criterion_id: 5, text: "Adequate organ function", verdict: "unknown", reason: "labs partial" },
        ],
      },
      { nct_id: "NCT004", rank: 4, brief_title: "Delta Trial", summary: "phase 2, recruiting", criteria: [] },
    ],
    timings_s: { total: 42 },
  };
}

// every top-3 trial ruled out, each for a different kind of reason:
// inclusion not met / exclusion applies / no failing criterion given (model's own call)
export function noMatchResult() {
  const r = matchResult();
  r.match.decision = "no_match";
  r.match.nct_id = null;
  r.match.tried[0].decision = "not_confirmed";
  r.match.tried[0].exclusion_criteria[0].verdict = "applies";
  r.match.tried[1].decision = "not_confirmed";
  r.trials = r.trials.filter((t) => t.nct_id !== "NCT004");
  return r;
}

// fake fetch Response
export function jsonResponse(body, status = 200) {
  return { ok: status < 400, status, json: async () => body };
}
