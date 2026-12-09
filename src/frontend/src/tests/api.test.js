// unit tests for api.js: the right request goes out (w the sign-in token), and api errors become
// readable messages. fetch + firebase are faked, so no api or sign-in is needed. fetchTopCriteria
// isn't tested: the UI doesn't call it (fetchMatch does retrieval itself)
import { beforeEach, describe, expect, it, vi } from "vitest";

// fake src/firebase.js: a signed-in user whose id token is "tok-123" (tests can set auth to null)
const fb = vi.hoisted(() => ({ auth: null }));
vi.mock("../firebase", () => fb);

import {
  apiFetch, fetchMatch, fetchPatients, fetchSavedResults, savePatient, saveResults, updateSavedResults,
} from "../api";
import { jsonResponse } from "./fixtures";

beforeEach(() => {
  fb.auth = { currentUser: { getIdToken: async () => "tok-123" } };
});

const PATIENT = { patient_id: "P001", age: 55 };

describe("fetchMatch", () => {
  it("POSTs the patient json and returns the response body", async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse({ ok: 1 }));
    vi.stubGlobal("fetch", fetch);
    await expect(fetchMatch(PATIENT)).resolves.toEqual({ ok: 1 });
    const [url, opts] = fetch.mock.calls[0];
    expect(url).toBe("/api/patients/match");
    expect(opts.method).toBe("POST");
    expect(JSON.parse(opts.body)).toEqual(PATIENT);
  });

  it("throws the api's error detail", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "gemini quota exceeded" }, 503)));
    await expect(fetchMatch(PATIENT)).rejects.toThrow("gemini quota exceeded");
  });

  it("falls back to the status code when the error body isn't json", async () => {
    const res = { ok: false, status: 502, json: () => Promise.reject(new Error("not json")) };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(res));
    await expect(fetchMatch(PATIENT)).rejects.toThrow("matching failed (502)");
  });
});

describe("apiFetch", () => {
  it("adds the signed-in user's token to the request", async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse({}));
    vi.stubGlobal("fetch", fetch);
    await apiFetch("/api/x", { method: "POST", headers: { "Content-Type": "application/json" } });
    expect(fetch).toHaveBeenCalledWith("/api/x", {
      method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer tok-123" },
    });
  });

  it("sends no token when nobody is signed in (or sign-in is off)", async () => {
    fb.auth = null;
    const fetch = vi.fn().mockResolvedValue(jsonResponse({}));
    vi.stubGlobal("fetch", fetch);
    await apiFetch("/api/x");
    expect(fetch).toHaveBeenCalledWith("/api/x", { headers: {} });
  });
});

describe("fetchPatients", () => {
  it("returns the list, or throws the api's message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse([{ patient_id: "P001" }])));
    await expect(fetchPatients()).resolves.toEqual([{ patient_id: "P001" }]);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "sign in required" }, 401)));
    await expect(fetchPatients()).rejects.toThrow("sign in required");
  });
});

describe("savePatient", () => {
  it("POSTs a new patient, PUTs one of the user's own", async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse({ patient_id: "U-1" }));
    vi.stubGlobal("fetch", fetch);
    await expect(savePatient({ patient_id: "S-1" })).resolves.toEqual({ patient_id: "U-1" });
    await savePatient({ patient_id: "S-1" }, "U-1/x");
    const [[newUrl, newOpts], [updUrl, updOpts]] = fetch.mock.calls;
    expect([newUrl, newOpts.method, JSON.parse(newOpts.body)]).toEqual(["/api/patients", "POST", { patient_id: "S-1" }]);
    expect([updUrl, updOpts.method]).toEqual(["/api/patients/U-1%2Fx", "PUT"]);  // id is url-encoded
  });

  it("throws the api's message, or the status when there isn't a usable one", async () => {
    const conflict = { detail: "you already have a patient with ID S-1" };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(conflict, 409)));
    await expect(savePatient({ patient_id: "S-1" })).rejects.toThrow(conflict.detail);
    // FastAPI's validation errors are a list, not a sentence
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: [{ msg: "bad" }] }, 422)));
    await expect(savePatient({})).rejects.toThrow("saving failed (422)");
  });
});

describe("saved results", () => {
  it("lists, saves and updates the user's saved results", async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse([{ match_id: "M-1" }]));
    vi.stubGlobal("fetch", fetch);
    await expect(fetchSavedResults()).resolves.toEqual([{ match_id: "M-1" }]);
    expect(fetch.mock.calls[0][0]).toBe("/api/matches");

    await saveResults("U-1", { age: 55 }, { match: {} }, { "NCT1:2": "met" });
    const [url, opts] = fetch.mock.calls[1];
    expect([url, opts.method]).toEqual(["/api/matches", "POST"]);
    expect(JSON.parse(opts.body)).toEqual({ patient_id: "U-1", patient: { age: 55 }, result: { match: {} }, answers: { "NCT1:2": "met" } });

    await updateSavedResults("M-1", { "NCT1:2": "not_met" });
    expect(fetch.mock.calls[2][0]).toBe("/api/matches/M-1");
    expect(fetch.mock.calls[2][1].method).toBe("PUT");
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ answers: { "NCT1:2": "not_met" } });
  });

  it("throws the api's message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "save the patient first" }, 404)));
    await expect(fetchSavedResults()).rejects.toThrow("save the patient first");
    await expect(saveResults("P001", {}, {}, {})).rejects.toThrow("save the patient first");
    await expect(updateSavedResults("M-x", {})).rejects.toThrow("save the patient first");
  });
});
