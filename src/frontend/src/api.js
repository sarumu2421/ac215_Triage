// calls to the triage api. relative "/api/..." urls go through vite's dev-server proxy
// (vite.config.js), which forwards them to the api container
import { auth } from "./firebase";

// fetch w the signed-in user's firebase id token, which the api requires (src/api/auth.py).
// getIdToken() returns a cached token and refreshes it when it's about to expire (1 h)
export async function apiFetch(url, options = {}) {
  const token = await auth?.currentUser?.getIdToken();
  const headers = { ...options.headers, ...(token ? { Authorization: `Bearer ${token}` } : {}) };
  return fetch(url, { ...options, headers });
}

// an api error -> Error w the api's message (FastAPI's {"detail": ...}) or the status code
async function failed(res, what) {
  const body = await res.json().catch(() => ({}));
  return new Error(typeof body.detail === "string" ? body.detail : `${what} failed (${res.status})`);
}

// the Patient Profile dropdown: the user's saved patients (mine: true) + the synthetic ones
export async function fetchPatients() {
  const res = await apiFetch("/api/patients");
  if (!res.ok) throw await failed(res, "loading patients");
  return res.json();
}

// save the form as a patient for this user. id = one of their saved patients -> update it,
// otherwise -> a new saved patient. returns the saved patient (its patient_id = the db id)
export async function savePatient(patient, id) {
  const res = await apiFetch(id ? `/api/patients/${encodeURIComponent(id)}` : "/api/patients", {
    method: id ? "PUT" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patient),
  });
  if (!res.ok) throw await failed(res, "saving");
  return res.json();
}

// RAG retrieval: the top-k inclusion criteria most similar to this patient.
// patient = toPatient(form) json (same shape as data/patients/chatgpt_patients.json).
// returns { patient_id, k, model, query_text, criteria: [{ rank, criterion_id, nct_id,
//   brief_title, overall_status, phase, section, position, text, similarity }] }
// not called from the UI - fetchMatch does retrieval itself as its first step
// k omitted -> the api's own default (DEFAULT_K in retrieval_api.py)
export async function fetchTopCriteria(patient, k) {
  const res = await apiFetch(`/api/patients/criteria${k ? `?k=${k}` : ""}`, {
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
  const res = await apiFetch(`/api/patients/match${k ? `?k=${k}` : ""}`, {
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

// ---------- saved results (the profile page) ----------
// a saved result = { match_id, patient_id, label, patient, result, answers, created_at, updated_at }:
// the patient as matched + the full fetchMatch() response + the review queue answers, for one of the
// user's saved patients. reopening it shows Candidate Trials again w/o re-running matching

// the profile page: the user's saved results, most recently changed first
export async function fetchSavedResults() {
  const res = await apiFetch("/api/matches");
  if (!res.ok) throw await failed(res, "loading saved results");
  return res.json();
}

// "Save results" on Candidate Trials. patientId = one of the user's saved patients (U-...)
export async function saveResults(patientId, patient, result, answers) {
  const res = await apiFetch("/api/matches", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ patient_id: patientId, patient, result, answers }),
  });
  if (!res.ok) throw await failed(res, "saving results");
  return res.json();
}

// "Update saved results": the review queue answers changed since the save
export async function updateSavedResults(matchId, answers) {
  const res = await apiFetch(`/api/matches/${encodeURIComponent(matchId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ answers }),
  });
  if (!res.ok) throw await failed(res, "updating saved results");
  return res.json();
}
