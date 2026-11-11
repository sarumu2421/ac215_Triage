// calls to the triage api. relative "/api/..." urls go through vite's dev-server proxy
// (vite.config.js), which forwards them to the api container

// RAG retrieval: the top-k inclusion criteria most similar to this patient.
// patient = toPatient(form) json (same shape as data/patients/chatgpt_patients.json).
// returns { patient_id, k, model, query_text, criteria: [{ rank, criterion_id, nct_id,
//   brief_title, overall_status, phase, section, position, text, similarity }] }
// not called from the UI - fetchMatch does retrieval itself as its first step
// k omitted -> the api's own default (DEFAULT_K in retrieval_api.py)
export async function fetchTopCriteria(patient, k) {
  const res = await fetch(`/api/patients/criteria${k ? `?k=${k}` : ""}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patient),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `retrieval failed (${res.status})`);
  }
  return res.json();
}

// full matching: retrieval (w demographic filter) -> semantic score + gemini rerank ->
// gemini inclusion check -> gemini best-trial pick -> gemini confirmation w exclusion
// criteria. slow (~1-3 min). k omitted -> the api's own default
// returns { patient_id, model, retrieval, match: { nct_id, brief_title, decision
//   ("confirmed" | "needs_review" | "not_confirmed" | "no_match"), clinical_reasoning,
//   patient_explanation, exclusion_criteria, tried }, inclusion_pick, trials: [...], timings_s }
// match.tried = the top 3 trials' full confirmation results (same fields as match), in ranking order
// match.patient_explanation is the plain-language text meant to be shown to the patient.
// called by "Find Candidate Trials" (findTrials() in App.jsx)
export async function fetchMatch(patient, k) {
  const res = await fetch(`/api/patients/match${k ? `?k=${k}` : ""}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patient),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `matching failed (${res.status})`);
  }
  return res.json();
}
