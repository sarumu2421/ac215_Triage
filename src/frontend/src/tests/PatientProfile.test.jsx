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
