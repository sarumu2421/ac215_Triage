// component tests for the sign-in page: firebase is faked (vi.mock), so no real sign-in happens -
// the tests check which firebase call each button makes and what the user sees when it fails
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

// fake src/firebase.js; tests flip FIREBASE_CONFIGURED
const fb = vi.hoisted(() => ({ FIREBASE_CONFIGURED: true, AUTH_DISABLED: false, auth: { app: "fake" }, googleProvider: { id: "google" } }));
vi.mock("../firebase", () => fb);
vi.mock("firebase/auth", () => ({
  signInWithEmailAndPassword: vi.fn(),
  createUserWithEmailAndPassword: vi.fn(),
  sendPasswordResetEmail: vi.fn(),
  signInWithPopup: vi.fn(),
}));

import {
  createUserWithEmailAndPassword, sendPasswordResetEmail, signInWithEmailAndPassword, signInWithPopup,
} from "firebase/auth";

import Login from "../Login.jsx";

beforeEach(() => {
  fb.FIREBASE_CONFIGURED = true;
});

async function fillIn(user, email = "coordinator@example.org", password = "secret1") {
  await user.type(screen.getByLabelText("Email"), email);
  await user.type(screen.getByLabelText("Password"), password);
}

describe("Login", () => {
  it("says what to set up when firebase isn't configured", () => {
    fb.FIREBASE_CONFIGURED = false;
    render(<Login />);
    expect(screen.getByText(/Sign-in isn't configured/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Continue with Google/ })).not.toBeInTheDocument();
  });

  it("signs in w email + password", async () => {
    signInWithEmailAndPassword.mockResolvedValue({});
    const user = userEvent.setup();
    render(<Login />);
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByText("Match breast cancer patients to clinical trials.")).toBeInTheDocument();
    await fillIn(user);
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(signInWithEmailAndPassword).toHaveBeenCalledWith(fb.auth, "coordinator@example.org", "secret1");
  });

  it("turns firebase errors into readable messages", async () => {
    const user = userEvent.setup();
    render(<Login />);
    await fillIn(user);
    signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/invalid-credential" });
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Wrong email or password.");
    // a code w/o a friendly message still says what went wrong
    signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/something-new" });
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Sign-in failed (auth/something-new).");
  });

  it("shows a busy button while signing in", async () => {
    let finish;
    signInWithEmailAndPassword.mockReturnValue(new Promise((r) => { finish = r; }));
    const user = userEvent.setup();
    render(<Login />);
    await fillIn(user);
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(screen.getByRole("button", { name: "Please wait…" })).toBeDisabled();
    finish({});
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("switches to creating an account and back", async () => {
    createUserWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/email-already-in-use" });
    const user = userEvent.setup();
    render(<Login />);
    await user.click(screen.getByRole("button", { name: "New here? Create an account" }));
    expect(screen.getByRole("heading", { name: "Create an account" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Forgot password?" })).not.toBeInTheDocument();

    await fillIn(user, "new@example.org", "longpass");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(createUserWithEmailAndPassword).toHaveBeenCalledWith(fb.auth, "new@example.org", "longpass");
    expect(screen.getByRole("alert")).toHaveTextContent("An account with this email already exists.");

    await user.click(screen.getByRole("button", { name: "Have an account? Sign in" }));
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();  // switching clears the old error
  });

  it("signs in w Google in a popup", async () => {
    signInWithPopup.mockResolvedValue({});
    const user = userEvent.setup();
    render(<Login />);
    await user.click(screen.getByRole("button", { name: /Continue with Google/ }));
    expect(signInWithPopup).toHaveBeenCalledWith(fb.auth, fb.googleProvider);
  });

  it("sends a password reset email (asks for the email first)", async () => {
    sendPasswordResetEmail.mockResolvedValue();
    const user = userEvent.setup();
    render(<Login />);
    await user.click(screen.getByRole("button", { name: "Forgot password?" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter your email first");
    expect(sendPasswordResetEmail).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("Email"), "coordinator@example.org");
    await user.click(screen.getByRole("button", { name: "Forgot password?" }));
    expect(sendPasswordResetEmail).toHaveBeenCalledWith(fb.auth, "coordinator@example.org");
    expect(screen.getByRole("status")).toHaveTextContent("Password reset email sent to coordinator@example.org.");
  });
});
