# frontend: web app

React + Vite. Started by `docker compose up` at http://localhost:3000. Setup and running: main [README](../../README.md).

## Details

- React 18 + Vite on port **3000** (http://localhost:3000). Locally it runs the Vite dev server (hot reload). CI and GKE run the **production image**: the built app served by nginx (see [Other Dockerfiles](../../docs/development.md#other-dockerfiles)). Pages follow the mockups from MS1: Patient Profile, Candidate Trials, Review Queue, shown in the header as numbered steps (1 › 2 › 3) that get a ✓ when done.
- **Login** (`Login.jsx`, `AuthGate.jsx`, `firebase.js`): Firebase Authentication with **Continue with Google** or email + password (create account, forgot password). Until someone signs in, only the login page shows. The user icon in the top right shows the email and **Sign out**. Needs the `VITE_FIREBASE_*` values in `.env`; `AUTH_DISABLED=1` skips login locally. In the production image these are read when the container starts (written to `/config.js` as `window.__TRIAGE_CONFIG__`), so one image works everywhere; `firebase.js` uses them first and falls back to Vite's `import.meta.env`. Every API call sends the user's token (`apiFetch` in `src/api.js`).
- **Patient Profile** is a form for the fields breast cancer trials check most often (demographics, stage, ER/PR/HER2, BRCA and tumor mutations, metastatic sites and CNS status, therapy history, labs, exclusion flags). A blank field means unknown and becomes `null` in the patient JSON. The dropdown fills the form from **My patients** (your saved ones) or **Synthetic patients** (the `patients` table, loaded with `docker compose run --rm patients`), via the API's `GET /patients`. **Save patient** saves the form to My patients (needs a Patient ID; **Save changes** when one of yours is loaded). Matching doesn't need saving.
- `src/patient.js` converts between the form and patient JSON in the same shape as the synthetic patients, plus `tumor_genomics` and `flags`. **Find Candidate Trials** sends that JSON to the API's `POST /patients/match` (about 25–90 s) and opens **Candidate Trials**, which shows:
  - a card for each of the top 3 trials from the final check, in ranking order, with its decision (Confirmed / Needs review / Not a match), the coordinator's `clinical_reasoning` and collapsible inclusion and exclusion verdicts. The best match is outlined.
  - a "No matching trial" message when all 3 are rejected.
  - the rest of the top 10 (#4–#10) below, with Gemini's one-line summary, marked "Needs review (exclusions not checked)".
  - The patient-facing `patient_explanation` isn't shown yet.
- **Review Queue** lists the criteria the model marked unknown in the top 3 trials. The coordinator answers them and clicks **Save answers**, and each trial's status (Confirmed / Needs review / Not a match) updates on both pages.
- **Save results + My Profile** (`SaveResults.jsx`, `Profile.jsx`): **Save results** on Candidate Trials saves the result for the matched patient (if it isn't a saved patient yet, a small form asks for a Patient ID and saves it first). After that, each **Save answers** in the Review Queue also updates the saved copy; **Update saved results** appears only if that automatic update failed. **My Profile** (account menu) shows collapsible **Saved results** (best match + the top 3 statuses with the answers applied; **Open results →** reopens it without a new match) and **My Saved Patients** (**Open patient** loads it into Patient Profile).
- No profile; waits for `api` to be healthy, so `docker compose up` starts it.
- **Calling the API:** the browser calls `/api/...` on port 3000, and Vite's dev server forwards it to the API with `/api` stripped (`server.proxy` in `vite.config.js`; target `API_URL`, set to `http://api:8000` by compose, or `http://localhost:8000` outside Docker). Same origin for the browser, so the API needs no CORS setup. `src/api.js` has `fetchMatch(patient)` for `POST /patients/match` (full matching) and `fetchTopCriteria(patient, k)` for `POST /patients/criteria` (retrieval only). `findTrials()` in `App.jsx` calls `fetchMatch`; `fetchTopCriteria` isn't used by the UI.
  - Production image: nginx forwards `/api/...` to `API_URL` the same way, but only if `API_URL` is set (CI sets it). On GKE it isn't set: the `triage-edge` nginx already sends `/api/...` to the API, so the frontend pod never needs to make outgoing connections.
- Mounts (dev only): `./src/frontend → /app` (hot reload).
- Without Docker: see [Local development environments](../../docs/development.md#frontend).

## Production image

Locally, `docker compose up` runs the Vite dev server (hot reload). The deployed app never runs it: CI and GKE use the `prod` stage of the Dockerfile, which serves the built app as static files.

- **Build:** the Dockerfile is multi-stage. `test` runs `npm test` (fails under 85% coverage), `build` runs `vite build` → `dist/` only after the tests pass, and `prod` copies just `dist/` into `nginxinc/nginx-unprivileged` (no Node, no source code).
- **nginx config** (`nginx/`): SPA routing, long caching for `/assets/`, and security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`). At startup, `40-triage-config.sh` writes `/config.js` with the Firebase settings, so the same image works in every environment.
- **On GKE** (`deploy/__main__.py`): the pods run as non-root with no privilege escalation, all Linux capabilities dropped, and no Kubernetes service-account token. A NetworkPolicy (`triage-frontend-no-egress`) blocks all outgoing traffic from the frontend pods, since they only answer requests.
- **Vite** is pinned to 5.4.21 in `package.json`.
