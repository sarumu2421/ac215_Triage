// component tests for My profile: the user's saved results (w their review answers applied) and
// saved patients, each w a button to open it. the api is faked (fetch)
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import Profile from "../Profile.jsx";
import { SYNTHETIC_PATIENT, jsonResponse, matchResult, noMatchResult } from "./fixtures";

const MINE = { ...SYNTHETIC_PATIENT, patient_id: "U-1", label: "S-9", mine: true };
const OTHER_MINE = { patient_id: "U-2", label: "", mine: true, age: 40, sex: "female" };
const SAVED = {
  match_id: "M-1", patient_id: "U-1", label: "S-9", patient: { age: 55, sex: "female", stage: "IV", HER2: "positive" },
  result: matchResult(), answers: {}, created_at: "2026-12-01T10:00:00", updated_at: "2026-12-02T10:00:00",
};

function setup({ results = [SAVED], patients = [MINE, OTHER_MINE, SYNTHETIC_PATIENT], fail = false } = {}) {
  vi.stubGlobal("fetch", vi.fn((url) => {
    if (fail) return Promise.resolve(jsonResponse({ detail: "sign in required" }, 401));
    if (url === "/api/matches") return Promise.resolve(jsonResponse(results));
    if (url === "/api/patients") return Promise.resolve(jsonResponse(patients));
    return Promise.reject(new Error(url));
  }));
  const onOpenResult = vi.fn();
  const onOpenPatient = vi.fn();
  const user = userEvent.setup();
  render(<Profile user={{ email: "coordinator@example.org" }} onOpenResult={onOpenResult} onOpenPatient={onOpenPatient} />);
  return { user, onOpenResult, onOpenPatient };
}

const card = (name) => screen.getByRole("heading", { name }).closest("section");

describe("Profile", () => {
  it("lists saved results w each top trial's status, and opens one", async () => {
    const { user, onOpenResult } = setup();
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    const results = (await screen.findByRole("heading", { name: /^Saved results \(1\)/ })).closest("section");
    expect(screen.getByText("coordinator@example.org")).toBeInTheDocument();
    expect(within(results).getByText("S-9")).toBeInTheDocument();
    expect(within(results).getByText(/55F · stage IV · HER2 positive · saved/)).toBeInTheDocument();
    expect(within(results).getByText("★ Alpha Trial")).toBeInTheDocument();
    expect(within(results).getByText("#1 Needs review")).toBeInTheDocument();
    expect(within(results).getByText("#2 Confirmed")).toBeInTheDocument();
    expect(within(results).getByText("#3 Not a match")).toBeInTheDocument();
    await user.click(within(results).getByRole("button", { name: "Open results →" }));
    expect(onOpenResult).toHaveBeenCalledWith(SAVED);
  });

  it("shows statuses as the review answers left them", async () => {
    // answering the best match's unknowns favourably confirms it
    setup({ results: [{ ...SAVED, answers: { "NCT001:2": "met", "NCT001:12": "does_not_apply" } }] });
    const results = (await screen.findByRole("heading", { name: /^Saved results \(1\)/ })).closest("section");
    expect(within(results).getByText("#1 Confirmed")).toBeInTheDocument();
  });

  it("says when a saved result had no matching trial", async () => {
    setup({ results: [{ ...SAVED, result: noMatchResult() }] });
    expect(await screen.findByText("No matching trial")).toBeInTheDocument();
  });

  it("lists only the user's own patients, w how many results each has, and opens one", async () => {
    const { user, onOpenPatient } = setup();
    const patients = (await screen.findByRole("heading", { name: /^My Saved Patients \(2\)/ })).closest("section");
    expect(within(patients).getByText("S-9")).toBeInTheDocument();
    expect(within(patients).getByText(/· 1 saved result$/)).toBeInTheDocument();
    expect(within(patients).getByText("(no ID)")).toBeInTheDocument();
    expect(within(patients).getByText("40F · stage ? · HER2 ? · 0 saved results")).toBeInTheDocument();
    expect(within(patients).queryByText("P001")).not.toBeInTheDocument();  // synthetic ones aren't listed
    await user.click(within(patients).getAllByRole("button", { name: "Open patient" })[0]);
    expect(onOpenPatient).toHaveBeenCalledWith(MINE);
  });

  it("explains what to do when nothing is saved yet", async () => {
    setup({ results: [], patients: [SYNTHETIC_PATIENT] });
    expect(await screen.findByText(/No saved results yet/)).toBeInTheDocument();
    expect(screen.getByText(/No saved patients yet/)).toBeInTheDocument();
    expect(card(/^Saved results \(0\)/)).toBeInTheDocument();
  });

  it("shows an error when the profile can't load", async () => {
    setup({ fail: true });
    expect(await screen.findByText("Couldn't load your profile (sign in required).")).toBeInTheDocument();
  });

  it("each card collapses + expands from the caret on its header", async () => {
    const { user } = setup();
    const results = (await screen.findByRole("heading", { name: /^Saved results \(1\)/ })).closest("section");
    const patients = screen.getByRole("heading", { name: /^My Saved Patients \(2\)/ }).closest("section");

    await user.click(within(results).getByRole("button", { name: "Collapse saved results" }));
    expect(results).toHaveClass("collapsed");
    expect(within(results).queryByRole("button", { name: "Open results →" })).not.toBeInTheDocument();  // hidden
    expect(patients).not.toHaveClass("collapsed");  // the other card stays open

    await user.click(within(patients).getByRole("button", { name: "Collapse my saved patients" }));
    expect(patients).toHaveClass("collapsed");
    await user.click(within(results).getByRole("button", { name: "Expand saved results" }));
    expect(results).not.toHaveClass("collapsed");
    expect(within(results).getByRole("button", { name: "Open results →" })).toBeInTheDocument();
  });
});
