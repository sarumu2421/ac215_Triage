// component tests for "Save results" on Candidate Trials: saves the match result under a saved
// patient, asks for a Patient ID first when the patient isn't saved, and updates the saved copy after
// more review queue answers. the api is faked (fetch)
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import SaveResults from "../SaveResults.jsx";
import { jsonResponse, matchResult } from "./fixtures";

const PATIENT = { patient_id: "S-9", age: 55, stage: "IV" };
const SAVED = (over = {}) => ({ match_id: "M-1", patient_id: "U-1", label: "S-9", answers: {}, ...over });

// fake api: POST /api/patients -> handlers.patient, POST /api/matches -> handlers.save, PUT -> handlers.update
function api(handlers) {
  const fetch = vi.fn((url, opts = {}) => {
    if (url === "/api/patients" && opts.method === "POST") return handlers.patient(JSON.parse(opts.body));
    if (url === "/api/matches" && opts.method === "POST") return handlers.save(JSON.parse(opts.body));
    if (url.startsWith("/api/matches/") && opts.method === "PUT") return handlers.update(url, JSON.parse(opts.body));
    return Promise.reject(new Error(`unexpected ${opts.method} ${url}`));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function setup(props) {
  const onSaved = vi.fn();
  const user = userEvent.setup();
  render(<SaveResults patient={PATIENT} result={matchResult()} answers={{}} savedPatientId={null} saved={null}
    onSaved={onSaved} {...props} />);
  return { user, onSaved };
}

describe("SaveResults", () => {
  it("saves straight away for a saved patient", async () => {
    const save = vi.fn(async (body) => jsonResponse(SAVED({ answers: body.answers }), 201));
    api({ save });
    const { user, onSaved } = setup({ savedPatientId: "U-1", answers: { "NCT001:2": "met" } });
    await user.click(screen.getByRole("button", { name: "Save results" }));
    expect(save).toHaveBeenCalledWith(expect.objectContaining({
      patient_id: "U-1", patient: PATIENT, answers: { "NCT001:2": "met" },
    }));
    expect(save.mock.calls[0][0].result.match.nct_id).toBe("NCT001");
    expect(onSaved).toHaveBeenCalledWith(SAVED({ answers: { "NCT001:2": "met" } }));
  });

  it("asks to save an unsaved patient first, then saves both", async () => {
    const patient = vi.fn(async (body) => jsonResponse({ ...body, patient_id: "U-7", label: body.patient_id, mine: true }, 201));
    const save = vi.fn(async (body) => jsonResponse(SAVED({ patient_id: body.patient_id }), 201));
    api({ patient, save });
    const { user, onSaved } = setup();
    await user.click(screen.getByRole("button", { name: "Save results" }));
    expect(screen.getByText(/This patient isn't saved yet/)).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();

    // the Patient ID starts as the one in the form; a blank one isn't accepted
    const id = screen.getByLabelText("Patient ID");
    expect(id).toHaveValue("S-9");
    await user.clear(id);
    await user.click(screen.getByRole("button", { name: "Save patient & results" }));
    expect(screen.getByRole("status")).toHaveTextContent("Enter a Patient ID to save this patient.");

    await user.type(id, "S-10");
    await user.click(screen.getByRole("button", { name: "Save patient & results" }));
    expect(patient).toHaveBeenCalledWith(expect.objectContaining({ patient_id: "S-10", age: 55 }));
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ patient_id: "U-7" }));
    expect(onSaved).toHaveBeenCalled();
    expect(screen.queryByText(/This patient isn't saved yet/)).not.toBeInTheDocument();
  });

  it("a retry after a failed save doesn't save the patient twice", async () => {
    const patient = vi.fn(async () => jsonResponse({ patient_id: "U-7" }, 201));
    const save = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "database unavailable" }, 503))
      .mockResolvedValueOnce(jsonResponse(SAVED({ patient_id: "U-7" }), 201));
    api({ patient, save });
    const { user, onSaved } = setup();
    await user.click(screen.getByRole("button", { name: "Save results" }));
    await user.click(screen.getByRole("button", { name: "Save patient & results" }));
    expect(screen.getByRole("status")).toHaveTextContent("Couldn't save: database unavailable");

    await user.click(screen.getByRole("button", { name: "Save patient & results" }));
    expect(patient).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledTimes(2);
    expect(onSaved).toHaveBeenCalledTimes(1);
  });

  it("shows why saving the patient failed, and Cancel closes the form", async () => {
    api({ patient: async () => jsonResponse({ detail: "you already have a patient with ID S-9" }, 409) });
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: "Save results" }));
    await user.click(screen.getByRole("button", { name: "Save patient & results" }));
    expect(screen.getByRole("status")).toHaveTextContent("Couldn't save: you already have a patient with ID S-9");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Patient ID")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("once saved and unchanged, the button says 'Saved ✓' and does nothing", () => {
    const saved = { id: "M-1", answers: { "NCT001:2": "met" } };
    setup({ savedPatientId: "U-1", saved, answers: { "NCT001:2": "met" } });
    expect(screen.getByRole("button", { name: "Saved ✓" })).toBeDisabled();
  });

  it("updates the saved copy w the new answers", async () => {
    const update = vi.fn(async (url, body) => jsonResponse(SAVED({ answers: body.answers })));
    api({ update });
    const saved = { id: "M-1", answers: {} };
    const { user, onSaved } = setup({ savedPatientId: "U-1", saved, answers: { "NCT001:12": "does_not_apply" } });
    await user.click(screen.getByRole("button", { name: "Update saved results" }));
    expect(update).toHaveBeenCalledWith("/api/matches/M-1", { answers: { "NCT001:12": "does_not_apply" } });
    expect(onSaved).toHaveBeenCalledWith(SAVED({ answers: { "NCT001:12": "does_not_apply" } }));
  });
});
