import {
  createUserWithEmailAndPassword, sendPasswordResetEmail, signInWithEmailAndPassword, signInWithPopup,
} from "firebase/auth";
import { useState } from "react";

import { FIREBASE_CONFIGURED, auth, googleProvider } from "./firebase";

// firebase error codes -> what the user should do
const MESSAGES = {
  "auth/invalid-credential": "Wrong email or password.",
  "auth/invalid-email": "That doesn't look like an email address.",
  "auth/user-disabled": "This account has been disabled.",
  "auth/email-already-in-use": "An account with this email already exists. Sign in instead.",
  "auth/weak-password": "Password must be at least 6 characters.",
  "auth/too-many-requests": "Too many attempts. Wait a minute and try again.",
  "auth/popup-closed-by-user": "Google sign-in was closed before it finished.",
  "auth/network-request-failed": "Couldn't reach the sign-in service. Check your connection.",
};
const message = (e) => MESSAGES[e.code] ?? `Sign-in failed (${e.code ?? e.message}).`;

// the page shown until someone is signed in (AuthGate in main.jsx). email + password (sign in or
// create an account) or Google. on success firebase fires onAuthStateChanged and AuthGate swaps in the app.
// styled like the homepage (Home.jsx): white w soft step-colored glows, its headline + the 3 steps
// on the left, the sign-in card on the right

// the 3 steps of the app, in their homepage colors (--step-1..3 in styles.css)
const STEPS = [
  ["Patient Profile", "Describe the patient"],
  ["Candidate Trials", "The 10 best-matching trials, top 3 explained"],
  ["Review Queue", "Answer what the record can't"],
];
export default function Login() {
  const [mode, setMode] = useState("signin"); // "signin" | "signup"
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const signup = mode === "signup";

  async function run(action) {
    setError("");
    setInfo("");
    setBusy(true);
    try {
      await action();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  function submit(e) {
    e.preventDefault();
    run(() => (signup ? createUserWithEmailAndPassword : signInWithEmailAndPassword)(auth, email, password));
  }

  function resetPassword() {
    if (!email) {
      setError("Enter your email first, then click Forgot password.");
      return;
    }
    run(async () => {
      await sendPasswordResetEmail(auth, email);
      setInfo(`Password reset email sent to ${email}.`);
    });
  }

  return (
    <div className="login-page">
      <div className="login-intro">
        <div className="login-brand">
          Triage
          <img src="/favicon.png" alt="" className="brand-logo" />
        </div>
        <p className="eyebrow">Clinical trial matching for breast cancer</p>
        <p className="display login-headline">Find the right trial for every patient.</p>
        <ol className="login-steps">
          {STEPS.map(([title, blurb], i) => (
            <li key={title} style={{ "--i": i }}>
              <span className={`step-num step-${i + 1}`} aria-hidden="true">{i + 1}</span>
              <span><b>{title}</b><span className="muted">{blurb}</span></span>
            </li>
          ))}
        </ol>
      </div>
      <section className="card login-card">
        <h1>{signup ? "Create an account" : "Sign in"}</h1>
        <p className="muted login-tagline">Match breast cancer patients to clinical trials.</p>

        {!FIREBASE_CONFIGURED ? (
          <p className="error">
            Sign-in isn't configured. Add VITE_FIREBASE_API_KEY, VITE_FIREBASE_AUTH_DOMAIN and
            VITE_FIREBASE_PROJECT_ID to .env, then restart the frontend.
          </p>
        ) : (
          <>
            <button type="button" className="secondary google-button" disabled={busy}
              onClick={() => run(() => signInWithPopup(auth, googleProvider))}>
              <GoogleLogo /> Continue with Google
            </button>
            <div className="login-divider"><span>or</span></div>
            <form onSubmit={submit} className="login-form">
              <label className="field">
                <span className="field-label">Email</span>
                <input type="email" autoComplete="email" required value={email}
                  onChange={(e) => setEmail(e.target.value)} />
              </label>
              <label className="field">
                <span className="field-label">Password</span>
                <input type="password" autoComplete={signup ? "new-password" : "current-password"} required
                  minLength={6} value={password} onChange={(e) => setPassword(e.target.value)} />
              </label>
              {error && <p className="error" role="alert">{error}</p>}
              {info && <p className="muted" role="status">{info}</p>}
              <button type="submit" className="primary" disabled={busy}>
                {busy ? "Please wait…" : signup ? "Create account" : "Sign in"}
              </button>
            </form>
            <div className="login-links">
              {!signup && (
                <button type="button" className="link" onClick={resetPassword} disabled={busy}>
                  Forgot password?
                </button>
              )}
              <button type="button" className="link" disabled={busy}
                onClick={() => { setMode(signup ? "signin" : "signup"); setError(""); setInfo(""); }}>
                {signup ? "Have an account? Sign in" : "New here? Create an account"}
              </button>
            </div>
          </>
        )}
      </section>
    </div>
  );
}

// google's multicolour "G" (their sign-in branding asks for the logo, not a plain letter)
function GoogleLogo() {
  return (
    <svg className="google-logo" viewBox="0 0 48 48" width="18" height="18" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}
