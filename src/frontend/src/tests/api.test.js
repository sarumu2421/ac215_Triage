// unit tests for api.js: the right request goes out, and api errors become readable messages.
// fetch is faked, so no api has to be running. only fetchMatch is tested: fetchTopCriteria isn't
// called by the UI (fetchMatch does retrieval itself)
import { describe, expect, it, vi } from "vitest";

import { fetchMatch } from "../api";
import { jsonResponse } from "./fixtures";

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
