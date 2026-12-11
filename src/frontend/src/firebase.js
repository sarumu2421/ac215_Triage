// firebase authentication: the login page signs in here, and api.js sends the signed-in user's
// id token to the api on every request (auth.py checks it). the config comes from .env via
// docker-compose.yaml (VITE_FIREBASE_*) - not secret, every browser that opens the site gets it.
// VITE_AUTH_DISABLED=1 (local dev only, w AUTH_DISABLED=1 for the api) skips login entirely
import { initializeApp } from "firebase/app";
import { GoogleAuthProvider, getAuth } from "firebase/auth";

// settings: the production image writes them into /config.js at start-up (window.__TRIAGE_CONFIG__,
// from its env vars - nginx/40-triage-config.sh); the vite dev server uses the VITE_* env vars
const runtime = (typeof window !== "undefined" && window.__TRIAGE_CONFIG__) || {};
const setting = (key) => runtime[key] || import.meta.env[key];

export const AUTH_DISABLED = setting("VITE_AUTH_DISABLED") === "1";

const config = {
  apiKey: setting("VITE_FIREBASE_API_KEY"),
  authDomain: setting("VITE_FIREBASE_AUTH_DOMAIN"),
  projectId: setting("VITE_FIREBASE_PROJECT_ID"),
};

// missing config -> no firebase; the login page says what to set instead of failing obscurely
export const FIREBASE_CONFIGURED = Boolean(config.apiKey && config.authDomain && config.projectId);

export const auth = !AUTH_DISABLED && FIREBASE_CONFIGURED ? getAuth(initializeApp(config)) : null;
export const googleProvider = new GoogleAuthProvider();
