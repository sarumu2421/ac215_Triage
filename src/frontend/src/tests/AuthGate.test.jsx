// component tests for AuthGate: the login page until someone is signed in, then the app. firebase is
// faked - the test plays firebase by calling the onAuthStateChanged listener w a user or null
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fb = vi.hoisted(() => ({ FIREBASE_CONFIGURED: true, AUTH_DISABLED: false, auth: null, googleProvider: {} }));
vi.mock("../firebase", () => fb);
vi.mock("firebase/auth", () => ({
  onAuthStateChanged: vi.fn(),
  signOut: vi.fn(),
  signInWithEmailAndPassword: vi.fn(),
  createUserWithEmailAndPassword: vi.fn(),
  sendPasswordResetEmail: vi.fn(),
  signInWithPopup: vi.fn(),
}));

import { onAuthStateChanged, signOut } from "firebase/auth";

import AuthGate from "../AuthGate.jsx";
import { jsonResponse } from "./fixtures";

beforeEach(() => {
  Object.assign(fb, { FIREBASE_CONFIGURED: true, AUTH_DISABLED: false, auth: null });
  // the app's Patient Profile loads the patient list on mount
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse([])));
});

describe("AuthGate", () => {
  it("waits for firebase, then shows the login page or the app", async () => {
    fb.auth = { app: "fake" };
    let report;
    const unsubscribe = vi.fn();
    onAuthStateChanged.mockImplementation((auth, listener) => { report = listener; return unsubscribe; });
    const user = userEvent.setup();
    const { unmount } = render(<AuthGate />);
    expect(screen.getByText("Loading…")).toBeInTheDocument();

    act(() => report(null));  // nobody signed in
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();

    act(() => report({ email: "coordinator@example.org" }));  // signed in
    expect(await screen.findByRole("heading", { name: "Find the right trial for every patient." })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Account" }));
    expect(screen.getByText("coordinator@example.org")).toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "Sign out" }));
    expect(signOut).toHaveBeenCalledWith(fb.auth);

    unmount();
    expect(unsubscribe).toHaveBeenCalled();  // stops listening when the page goes away
  });

  it("shows the login page when firebase isn't configured", () => {
    fb.FIREBASE_CONFIGURED = false;
    render(<AuthGate />);
    expect(screen.getByText(/Sign-in isn't configured/)).toBeInTheDocument();
    expect(onAuthStateChanged).not.toHaveBeenCalled();
  });

  it("w sign-in turned off (local dev), goes straight to the app as the dev user", async () => {
    fb.AUTH_DISABLED = true;
    const user = userEvent.setup();
    render(<AuthGate />);
    expect(await screen.findByRole("heading", { name: "Find the right trial for every patient." })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Account" }));
    expect(screen.getByText("dev-user (sign-in off)")).toBeInTheDocument();
    // nothing to sign out of
    expect(screen.queryByRole("menuitem", { name: "Sign out" })).not.toBeInTheDocument();
  });
});
