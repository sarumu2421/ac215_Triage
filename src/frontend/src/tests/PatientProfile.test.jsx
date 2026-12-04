// component tests for the Patient Profile page: render the real form in jsdom, click/type like a
// user, check what's shown and what ends up in the form state. GET /api/patients is faked
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import PatientProfile from "../PatientProfile.jsx";
import { emptyForm } from "../patient";
import { SYNTHETIC_PATIENT, jsonResponse } from "./fixtures";

// App normally owns the form state; this stands in for it and prints the state so tests can read it
function Harness({ onSubmit = () => {} }) {
  const [form, setForm] = useState(emptyForm);
  return (
    <>
      <PatientProfile form={form} setForm={setForm} onSubmit={onSubmit} />
      <pre data-testid="form">{JSON.stringify(form)}</pre>
    </>
  );
}

const formState = () => JSON.parse(screen.getByTestId("form").textContent);

function setup({ patients = [SYNTHETIC_PATIENT], fetchImpl, onSubmit } = {}) {
  vi.stubGlobal("fetch", fetchImpl ?? vi.fn().mockResolvedValue(jsonResponse(patients)));
  const user = userEvent.setup();
  render(<Harness onSubmit={onSubmit} />);
  return user;
}

describe("PatientProfile", () => {
  it("starts as a blank new patient w all 6 required fields flagged", async () => {
    setup();
    expect(screen.getByRole("heading", { name: "New patient" })).toBeInTheDocument();
    expect(screen.getByText(/6 required fields empty/)).toBeInTheDocument();
    // the synthetic patient dropdown fills from GET /api/patients
    expect(await screen.findByRole("option", { name: /P001 · 55F · stage IV · HER2 positive/ })).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/patients", expect.anything());
  });

  it("loading a synthetic patient fills the form; Clear empties it", async () => {
    const user = setup();
    await screen.findByRole("option", { name: /P001/ });
    await user.selectOptions(screen.getByLabelText("Load synthetic patient"), "P001");

    expect(screen.getByRole("heading", { name: "Patient #P001" })).toBeInTheDocument();
    // the summary box above the form was removed
    expect(screen.queryByText(SYNTHETIC_PATIENT.one_line_summary)).not.toBeInTheDocument();
    expect(screen.getByText("All required fields filled")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Age/)).toHaveValue(55);
    // CNS mets present -> the follow-up questions appear
    expect(screen.getByLabelText("CNS mets stable")).toHaveValue("no");

    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.getByRole("heading", { name: "New patient" })).toBeInTheDocument();
    expect(formState().age).toBe("");
  });

  it("shows a message when the api can't be reached", async () => {
    setup({ fetchImpl: vi.fn().mockResolvedValue(jsonResponse({}, 500)) });
    expect(await screen.findByText(/Couldn't load patients \(loading patients failed \(500\)\)/)).toBeInTheDocument();
  });

  it("submitting w required fields empty lists them and doesn't search", async () => {
    const onSubmit = vi.fn();
    const user = setup({ onSubmit });
    await user.click(screen.getByRole("button", { name: /Find Candidate Trials/ }));
    expect(screen.getByText("Required to search: Age, Sex, Stage, ER status, PR status, HER2 status")).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("filling the required fields by hand allows the search", async () => {
    const onSubmit = vi.fn();
    const user = setup({ onSubmit });
    await user.type(screen.getByLabelText(/^Age/), "48");
    await user.selectOptions(screen.getByLabelText(/^Sex/), "female");
    await user.selectOptions(screen.getByLabelText(/^Stage/), "IIA");
    await user.selectOptions(screen.getAllByLabelText(/^ER status/)[0], "positive");
    await user.type(screen.getByLabelText("ER percent"), "70");
    await user.selectOptions(screen.getAllByLabelText(/^PR status/)[0], "negative");
    await user.selectOptions(screen.getByLabelText(/^HER2 status/), "negative");
    expect(screen.getByText(/1 required field empty|All required fields filled/)).toHaveTextContent("All required fields filled");

    await user.click(screen.getByRole("button", { name: /Find Candidate Trials/ }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(formState()).toMatchObject({ age: "48", ER_status: "positive", ER_percent: "70" });
  });

  it("checkboxes toggle metastatic sites and exclusion flags", async () => {
    const user = setup();
    await user.click(screen.getByRole("checkbox", { name: "bone" }));
    await user.click(screen.getByRole("checkbox", { name: "lung" }));
    await user.click(screen.getByRole("checkbox", { name: "bone" }));
    expect(formState().metastatic_sites).toEqual(["lung"]);

    await user.click(screen.getByRole("checkbox", { name: "HIV" }));
    expect(formState().flags.hiv).toBe(true);
  });

  it("therapy / surgery / radiation rows can be added, edited and removed", async () => {
    const user = setup();
    await user.click(screen.getByRole("button", { name: "+ Add therapy" }));
    await user.type(screen.getByLabelText("Medication / regimen"), "tamoxifen");
    await user.selectOptions(screen.getByLabelText("Setting"), "adjuvant");
    expect(formState().treatments).toEqual([
      { drug_or_procedure: "tamoxifen", setting: "adjuvant", line: "", start_date: "", end_date: "", reason_stopped: "" },
    ]);

    await user.click(screen.getByRole("button", { name: "+ Add surgery" }));
    await user.click(screen.getByRole("button", { name: "+ Add radiation" }));
    expect(formState().surgeries).toHaveLength(1);
    expect(formState().radiation).toHaveLength(1);

    const therapyRow = screen.getByLabelText("Medication / regimen").closest("tr");
    await user.click(within(therapyRow).getByRole("button", { name: "Remove" }));
    expect(formState().treatments).toEqual([]);
  });
});

// ---------- saving: Save patient stores the form for the signed-in user ----------

const MINE = { ...SYNTHETIC_PATIENT, patient_id: "U-1", label: "S-9", mine: true, age: 40 };

// fake api: GET /api/patients -> patients; anything else (POST/PUT /api/patients...) -> save()
function saveApi(save, patients = [MINE, SYNTHETIC_PATIENT]) {
  const fetch = vi.fn((url, opts = {}) => (
    url === "/api/patients" && !opts.method ? Promise.resolve(jsonResponse(patients)) : save(url, opts)));
  return setup({ fetchImpl: fetch });
}

const saveButton = () => screen.getByRole("button", { name: /^Save (patient|changes)$/ });

describe("PatientProfile saving", () => {
  it("lists the user's own patients apart from the synthetic ones", async () => {
    saveApi(vi.fn());
    const mine = await screen.findByRole("group", { name: "My patients" });
    expect(within(mine).getByRole("option", { name: /S-9 · 40F/ })).toBeInTheDocument();
    const synthetic = screen.getByRole("group", { name: "Synthetic patients" });
    expect(within(synthetic).getByRole("option", { name: /P001 · 55F/ })).toBeInTheDocument();
  });

  it("needs a Patient ID to save (but not to find trials)", async () => {
    const save = vi.fn();
    const user = saveApi(save);
    await user.click(saveButton());
    expect(screen.getByRole("status")).toHaveTextContent("Enter a Patient ID to save this patient.");
    expect(screen.getByLabelText("Patient ID")).toHaveFocus();
    expect(save).not.toHaveBeenCalled();
  });

  it("saves a new patient, then further saves update it", async () => {
    const save = vi.fn(async (url, opts) => jsonResponse(
      { ...JSON.parse(opts.body), patient_id: "U-2", label: "S-1", mine: true }, 201));
    const user = saveApi(save);
    await screen.findByRole("group", { name: "My patients" });
    await user.type(screen.getByLabelText("Patient ID"), "S-1");
    await user.type(screen.getByLabelText(/^Age/), "48");
    await user.click(saveButton());

    const [url, opts] = save.mock.calls[0];
    expect([url, opts.method]).toEqual(["/api/patients", "POST"]);
    expect(JSON.parse(opts.body)).toMatchObject({ patient_id: "S-1", age: 48 });
    expect(await screen.findByRole("status")).toHaveTextContent("Saved to My patients as S-1");
    // now one of theirs: listed, selected, and the button updates it
    expect(within(screen.getByRole("group", { name: "My patients" })).getByRole("option", { name: /S-1/ }))
      .toBeInTheDocument();
    expect(saveButton()).toHaveTextContent("Save changes");

    // editing clears the "Saved" note; saving again PUTs to the new patient
    await user.type(screen.getByLabelText(/^Age/), "9");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    await user.click(saveButton());
    expect(save.mock.calls[1].slice(0, 1).concat(save.mock.calls[1][1].method)).toEqual(["/api/patients/U-2", "PUT"]);
  });

  it("loading one of the user's patients shows the ID they typed and updates it", async () => {
    const save = vi.fn(async (url, opts) => jsonResponse({ ...MINE, ...JSON.parse(opts.body), patient_id: "U-1" }));
    const user = saveApi(save);
    await screen.findByRole("group", { name: "My patients" });
    await user.selectOptions(screen.getByLabelText("Load synthetic patient"), "U-1");
    expect(screen.getByLabelText("Patient ID")).toHaveValue("S-9");  // not the generated U-1
    expect(saveButton()).toHaveTextContent("Save changes");
    await user.click(saveButton());
    expect(save.mock.calls[0][0]).toBe("/api/patients/U-1");
    expect(save.mock.calls[0][1].method).toBe("PUT");
  });

  it("shows why a save failed", async () => {
    const save = vi.fn(async () => jsonResponse({ detail: "you already have a patient with ID S-9" }, 409));
    const user = saveApi(save);
    await screen.findByRole("group", { name: "My patients" });
    await user.type(screen.getByLabelText("Patient ID"), "S-9");
    await user.click(saveButton());
    expect(await screen.findByRole("status")).toHaveTextContent("Couldn't save: you already have a patient with ID S-9");
  });
});
