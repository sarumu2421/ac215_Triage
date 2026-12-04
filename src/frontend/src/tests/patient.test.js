// unit tests for patient.js: converting between the form's state and the patient json the api
// receives, plus the form's validation. plain functions, no browser needed
import { describe, expect, it } from "vitest";

import { LABS, emptyForm, missingFields, patientLine, requiredErrors, toForm, toPatient } from "../patient";
import { SYNTHETIC_PATIENT } from "./fixtures";

describe("toForm (synthetic patient json -> form)", () => {
  const f = toForm(SYNTHETIC_PATIENT);

  it("copies simple fields as strings", () => {
    expect(f.patient_id).toBe("P001");
    expect(f.age).toBe("55");
    expect(f.ECOG).toBe("1");
    expect(f.histology).toBe("invasive ductal carcinoma");
  });

  it("splits receptor text into status + percent", () => {
    expect([f.ER_status, f.ER_percent]).toEqual(["positive", "90"]);
    expect([f.PR_status, f.PR_percent]).toEqual(["negative", "<1"]);
  });

  it("reads BRCA, pregnancy and CNS fields", () => {
    expect(f.BRCA).toBe("positive (BRCA2)");
    expect(f.pregnancy).toBe("not applicable");
    expect(f.cns).toEqual({ present: "yes", treated: "yes", stable: "no", last_mri: "2024-01-10" });
  });

  it("detects mutations + exclusion flags from comorbidity text", () => {
    expect(f.mutations).toEqual({ PIK3CA: "detected", ESR1: "", "AKT1/PTEN": "" });
    expect(f.flags.hepatitis).toBe(true);
    expect(f.flags.cardiac).toBe(false);
  });

  it("maps list fields; a therapy w no end date is ongoing", () => {
    expect(f.metastatic_sites).toEqual(["bone", "liver"]);
    expect(f.treatments[0].reason_stopped).toBe("completed");
    expect(f.treatments[1].reason_stopped).toBe("ongoing");
    expect(f.current_medications).toBe("letrozole\nmetformin");
    expect(f.labs.ANC).toBe("2.1");
  });

  it("handles a patient with almost nothing filled in", () => {
    const g = toForm({ patient_id: "P9", comorbidities: ["none"] });
    expect(g.age).toBe("");
    expect(g.histology).toBe("");
    expect(g.cns).toEqual({ present: "", treated: "", stable: "", last_mri: "" });
    expect(g.comorbidities).toBe("");
  });

  it("maps an unlisted histology to 'other' and a receptor w/o a percent", () => {
    const g = toForm({ histology: "mucinous carcinoma", ER: "low" });
    expect(g.histology).toBe("other");
    expect([g.ER_status, g.ER_percent]).toEqual(["low", ""]);
  });
});

describe("toPatient (form -> patient json for the api)", () => {
  it("turns blanks into null", () => {
    const p = toPatient(emptyForm());
    expect(p.patient_id).toBeNull();
    expect(p.age).toBeNull();
    expect(p.ER).toBeNull();
    expect(p.brain_CNS_metastases).toEqual({ present: null, treated: null, stable: null, last_brain_MRI_date: null });
    expect(p.comorbidities).toEqual([]);
  });

  it("round-trips a synthetic patient's key fields", () => {
    const p = toPatient(toForm(SYNTHETIC_PATIENT));
    expect(p.age).toBe(55);
    expect(p.ER).toBe("positive (90%)");
    expect(p.metastatic_sites).toEqual([{ site: "bone", details: null }, { site: "liver", details: null }]);
    expect(p.brain_CNS_metastases).toEqual({ present: true, treated: true, stable: false, last_brain_MRI_date: "2024-01-10" });
    expect(p.tumor_genomics).toEqual({ PIK3CA: "detected", ESR1: null, "AKT1/PTEN": null, "PD-L1": null });
    expect(p.treatment_history[1]).toMatchObject({ line: 2, end_date: null, reason_stopped: null });
    expect(p.recent_labs.platelets_x10_9_per_L).toBe(210);
    expect(p.current_medications).toEqual(["letrozole", "metformin"]);
    expect(p.missing_fields).toEqual([]);
  });

  it("drops CNS treated/stable when there are no CNS mets", () => {
    const f = { ...emptyForm(), cns: { present: "no", treated: "yes", stable: "yes", last_mri: "" } };
    expect(toPatient(f).brain_CNS_metastases).toMatchObject({ present: false, treated: null, stable: null });
  });
});

describe("requiredErrors", () => {
  it("lists every required field when the form is empty", () => {
    expect(requiredErrors(emptyForm())).toEqual(["Age", "Sex", "Stage", "ER status", "PR status", "HER2 status"]);
  });

  it("is empty once they're filled", () => {
    expect(requiredErrors(toForm(SYNTHETIC_PATIENT))).toEqual([]);
  });
});

describe("missingFields", () => {
  it("lists optional fields trials often check, but not LVEF / pregnancy by default", () => {
    const m = missingFields(emptyForm());
    expect(m).toContain("ECOG performance status");
    expect(m).toContain(LABS[0].label);
    expect(m).not.toContain("LVEF");
    expect(m).not.toContain("pregnancy status");
  });

  it("asks for LVEF when HER2+ and pregnancy when premenopausal", () => {
    const f = { ...emptyForm(), HER2: "positive", sex: "female", menopausal_status: "premenopausal" };
    expect(missingFields(f)).toEqual(expect.arrayContaining(["LVEF", "pregnancy status"]));
  });
});

describe("patientLine", () => {
  it("summarises a patient in one line", () => {
    const p = toPatient(toForm(SYNTHETIC_PATIENT));
    expect(patientLine(p)).toBe("Patient #P001 · 55F · stage IV · ER positive (90%), PR negative (<1%), HER2 positive");
  });
});
