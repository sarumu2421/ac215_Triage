import { onAuthStateChanged, signOut } from "firebase/auth";
import { useEffect, useState } from "react";

import App from "./App.jsx";
import { AUTH_DISABLED, auth } from "./firebase";
import Login from "./Login.jsx";

// shows the login page until someone is signed in, then the app (w their email + Sign out in the
// top bar). firebase keeps the sign-in across reloads, so a returning user goes straight to the app
export default function AuthGate() {
  // undefined = still checking (brief, on page load), null = signed out, object = signed in
  const [user, setUser] = useState(AUTH_DISABLED ? { email: "dev-user (sign-in off)" } : auth ? undefined : null);

  useEffect(() => (auth ? onAuthStateChanged(auth, setUser) : undefined), []);

  if (user === undefined) {
    return <div className="login-page"><p className="muted">Loading…</p></div>;
  }
  if (!user) return <Login />;
  return <App user={user} onSignOut={auth ? () => signOut(auth) : undefined} />;
}
