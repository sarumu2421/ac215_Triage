// component tests for the whole app (App + Candidate Trials + Review Queue pages): load a patient,
// find trials, look at the results, answer the review queue. the api is faked: GET /api/patients
// returns one synthetic patient, POST /api/patients/match returns whatever the test sets up
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import App from "../App.jsx";
import { SYNTHETIC_PATIENT, jsonResponse, matchResult, noMatchResult } from "./fixtures";

// match = () => Promise<fake Response> for POST /api/patients/match
function mockApi(match) {
  const fetch = vi.fn((url) => {
    if (url === "/api/patients") return Promise.resolve(jsonResponse([SYNTHETIC_PATIENT]));
    if (url.startsWith("/api/patients/match")) return match();
    return Promise.reject(new Error(`unexpected url ${url}`));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

// a request that stays pending until the test resolves it (to see the loading state)
function deferred() {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
}

const tab = (name) => screen.getByRole("button", { name });

// render the app, open Patient Profile from the homepage, load synthetic patient P001 and click
// Find Candidate Trials
async function findTrialsFor(match) {
  const fetch = mockApi(match);
  const user = userEvent.setup();
  render(<App />);
  await user.click(tab("Patient Profile"));
  await screen.findByRole("option", { name: /P001/ });
  await user.selectOptions(screen.getByLabelText("Load synthetic patient"), "P001");
  await user.click(screen.getByRole("button", { name: /Find Candidate Trials/ }));
  return { user, fetch };
}
const trialCard = (title) => screen.getByRole("link", { name: title }).closest("section");

describe("App navigation + empty states", () => {
  it("opens on the homepage, whose buttons lead to each step and the wordmark leads back", async () => {
    mockApi(() => Promise.reject(new Error("not called")));
    const user = userEvent.setup();
    render(<App />);
    expect(screen.getByRole("heading", { name: "Find the right trial for every patient." })).toBeInTheDocument();
    expect(screen.getByText(/You get the 10 best-matching trials, ranked/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Open Candidate Trials →" }));
    expect(screen.getByText("Fill in a patient profile and click Find Candidate Trials.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Triage home" }));
    await user.click(screen.getByRole("button", { name: /Answer the unknowns/ }));
    expect(screen.getByText(/Find candidate trials for a patient first/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Triage home" }));
    await user.click(screen.getByRole("button", { name: "Start with a patient →" }));
    expect(screen.getByRole("heading", { name: "New patient" })).toBeInTheDocument();
  });

  it("homepage section dots jump to their section", async () => {
    mockApi(() => Promise.reject(new Error("not called")));
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    const user = userEvent.setup();
    render(<App />);
    await user.click(screen.getByRole("button", { name: "Get started section" }));
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "center" });
    expect(scrollIntoView.mock.contexts[0].id).toBe("scene-start");
    await user.click(screen.getByRole("button", { name: "See how it works" }));
    expect(scrollIntoView.mock.contexts[1].id).toBe("scene-profile");
    delete Element.prototype.scrollIntoView;
  });

  it("before any search, the results pages explain what to do", async () => {
    mockApi(() => Promise.reject(new Error("not called")));
    const user = userEvent.setup();
    render(<App />);
    await user.click(tab("Candidate Trials"));
    expect(screen.getByText("Fill in a patient profile and click Find Candidate Trials.")).toBeInTheDocument();
    await user.click(tab("Review Queue"));
    expect(screen.getByText(/Find candidate trials for a patient first/)).toBeInTheDocument();
    await user.click(tab("Patient Profile"));
    expect(screen.getByRole("heading", { name: "New patient" })).toBeInTheDocument();
  });
});

describe("Candidate Trials", () => {
  it("shows a progress bar while matching, then the results", async () => {
    const req = deferred();
    const { user, fetch } = await findTrialsFor(() => req.promise);

    // sends the form as patient json
    const [, opts] = fetch.mock.calls.find(([url]) => url.startsWith("/api/patients/match"));
    expect(JSON.parse(opts.body)).toMatchObject({ patient_id: "P001", age: 55, HER2: "positive" });

    expect(screen.getByRole("heading", { name: "Candidate Trials" })).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(screen.getByText(/this usually takes 25–90 seconds/)).toBeInTheDocument();
    // the review queue waits for matching too
    await user.click(tab("Review Queue"));
    expect(screen.getByText(/Matching in progress/)).toBeInTheDocument();
    await user.click(tab("Candidate Trials"));

    await act(async () => req.resolve(jsonResponse(matchResult())));
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.getByText(/Patient #P001 · 55F · stage IV/)).toBeInTheDocument();

    const best = trialCard("Alpha Trial");
    expect(best).toHaveClass("chosen");
    expect(within(best).getByText("★ Best match")).toBeInTheDocument();
    expect(within(best).getByText("Needs review")).toBeInTheDocument();
    expect(within(best).getByText(/Alpha reasoning/)).toBeInTheDocument();
    // criteria summary lines count each verdict
    expect(within(best).getByText("Inclusion criteria (2) · 1 unknown, 1 met")).toBeInTheDocument();
    expect(within(trialCard("Beta Trial")).getByText("Exclusion criteria (2) · 2 don't apply")).toBeInTheDocument();
    expect(within(trialCard("Beta Trial")).getByText("Confirmed")).toBeInTheDocument();
    expect(within(trialCard("Gamma Trial")).getByText("Not a match")).toBeInTheDocument();

    // lower-ranked candidates (inclusion-only check) in their own card
    expect(screen.getByText("Other candidate trials (1)")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Delta Trial" })).toHaveAttribute("href", "https://clinicaltrials.gov/study/NCT004");
    expect(screen.getByText("NCT004 · phase 2, recruiting")).toBeInTheDocument();
  });

  it("shows the api's error when matching fails", async () => {
    await findTrialsFor(() => Promise.resolve(jsonResponse({ detail: "gemini unavailable" }, 503)));
    expect(await screen.findByText("Matching failed: gemini unavailable")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("explains when none of the top trials is a match", async () => {
    await findTrialsFor(() => Promise.resolve(jsonResponse(noMatchResult())));
    expect(await screen.findByRole("heading", { name: "No matching trial" })).toBeInTheDocument();
    expect(screen.getByText(/None of the top 3 trials passed the final check/)).toBeInTheDocument();
    // every trial was in the top 3 -> no "other candidates" card
    expect(screen.queryByText(/Other candidate trials/)).not.toBeInTheDocument();
  });

});

describe("Review Queue", () => {
  it("answering a trial's unknowns updates its status everywhere", async () => {
    const { user } = await findTrialsFor(() => Promise.resolve(jsonResponse(matchResult())));
    await user.click(await screen.findByRole("button", { name: "Resolve unknowns →" }));

    expect(screen.getByRole("heading", { name: "Review Queue" })).toBeInTheDocument();
    expect(screen.getByText("trial to check ·", { exact: false })).toHaveTextContent("1 trial to check · 2 criteria");

    // only the best match has open unknowns; Beta has none and Gamma is already out
    const card = trialCard("Alpha Trial");
    expect(screen.queryByRole("link", { name: "Beta Trial" })).not.toBeInTheDocument();
    expect(within(card).getByText(/Inclusion 1 met · 1 unknown \| Exclusion 1 don't apply · 1 unknown/)).toBeInTheDocument();
    const save = within(card).getByRole("button", { name: "Save answers" });
    expect(save).toBeDisabled();

    // answers are a draft until saved
    await user.click(within(card).getByRole("button", { name: "Met" }));
    await user.click(within(card).getByRole("button", { name: "Doesn't apply" }));
    expect(within(card).getByText("Unsaved changes")).toBeInTheDocument();
    expect(within(card).getByText("Needs review")).toBeInTheDocument();

    await user.click(save);
    expect(within(card).getByText("All answers saved")).toBeInTheDocument();
    expect(within(card).getByText("Confirmed")).toBeInTheDocument();
    expect(within(card).getByText(/all criteria resolved/)).toBeInTheDocument();
    expect(screen.getByText("trials to check ·", { exact: false })).toHaveTextContent("0 trials to check · 0 criteria");

    // the candidate trials page shows the new status + who decided each criterion
    await user.click(tab("Candidate Trials"));
    const best = trialCard("Alpha Trial");
    expect(within(best).getByText("Confirmed")).toBeInTheDocument();
    expect(within(best).getByText(/Status updated from the coordinator's review answers/)).toBeInTheDocument();
    expect(within(best).getByText("Set by coordinator. Model said: no imaging report")).toBeInTheDocument();
  });

  it("w every trial ruled out, there's nothing to review and each reason is listed", async () => {
    const { user } = await findTrialsFor(() => Promise.resolve(jsonResponse(noMatchResult())));
    await screen.findByRole("heading", { name: "No matching trial" });
    await user.click(tab("Review Queue"));

    expect(screen.getByText(/Nothing to review/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "#1 · #2 · #3 — Already not a match" })).toBeInTheDocument();
    expect(screen.getByText("— exclusion applies: Active hepatitis B infection")).toBeInTheDocument();
    expect(screen.getByText("— excluded by the model's final check")).toBeInTheDocument();
    expect(screen.getByText(/They're already excluded/)).toBeInTheDocument();
  });
});

describe("My Profile", () => {
  const MINE = { ...SYNTHETIC_PATIENT, patient_id: "U-1", label: "S-9", mine: true };
  const SAVED = {
    match_id: "M-1", patient_id: "U-1", label: "S-9", patient: { ...SYNTHETIC_PATIENT, patient_id: "S-9" },
    result: matchResult(), answers: {}, created_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00",
  };

  // PUT /api/matches/M-1 (automatic update of the saved answers) - a test can make it fail
  let putReply;
  function profileApi(put = (body) => Promise.resolve(jsonResponse({ ...SAVED, answers: body.answers }))) {
    putReply = put;
    const fetch = vi.fn((url, opts = {}) => {
      if (url === "/api/patients" && !opts.method) return Promise.resolve(jsonResponse([MINE, SYNTHETIC_PATIENT]));
      if (url === "/api/matches" && !opts.method) return Promise.resolve(jsonResponse([SAVED]));
      if (url === "/api/matches" && opts.method === "POST") return Promise.resolve(jsonResponse(SAVED, 201));
      if (url === "/api/matches/M-1" && opts.method === "PUT") return putReply(JSON.parse(opts.body));
      if (url.startsWith("/api/patients/match")) return Promise.resolve(jsonResponse(matchResult()));
      return Promise.reject(new Error(`unexpected url ${url}`));
    });
    vi.stubGlobal("fetch", fetch);
    return fetch;
  }

  async function openProfile(user) {
    await user.click(screen.getByRole("button", { name: "Account" }));
    await user.click(screen.getByRole("menuitem", { name: "My Profile" }));
    await screen.findByRole("heading", { name: /^Saved results \(1\)/ });
  }

  it("reopens a saved result on Candidate Trials w/o running matching again", async () => {
    const fetch = profileApi();
    const user = userEvent.setup();
    render(<App user={{ email: "coordinator@example.org" }} onSignOut={vi.fn()} />);
    await openProfile(user);
    await user.click(screen.getByRole("button", { name: "Open results →" }));

    expect(screen.getByRole("heading", { name: "Candidate Trials" })).toBeInTheDocument();
    expect(trialCard("Alpha Trial")).toHaveClass("chosen");
    expect(screen.getByRole("button", { name: "Saved ✓" })).toBeDisabled();
    expect(fetch.mock.calls.some(([url]) => url.startsWith("/api/patients/match"))).toBe(false);
  });

  it("opens a saved patient, and its results save under it w/o asking again", async () => {
    const fetch = profileApi();
    const user = userEvent.setup();
    render(<App user={{ email: "coordinator@example.org" }} onSignOut={vi.fn()} />);
    await openProfile(user);
    await user.click(screen.getByRole("button", { name: "Open patient" }));

    expect(screen.getByRole("heading", { name: "Patient #S-9" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Save changes" })).toBeInTheDocument();  // it's one of theirs
    await user.click(screen.getByRole("button", { name: /Find Candidate Trials/ }));
    await user.click(await screen.findByRole("button", { name: "Save results" }));

    const [, opts] = fetch.mock.calls.find(([url, o]) => url === "/api/matches" && o?.method === "POST");
    expect(JSON.parse(opts.body).patient_id).toBe("U-1");
    expect(await screen.findByRole("button", { name: "Saved ✓" })).toBeDisabled();
  });

  // reopen the saved result, answer the best match's two unknowns in the Review Queue and save them
  async function answerReviewQueue(user) {
    render(<App user={{ email: "coordinator@example.org" }} onSignOut={vi.fn()} />);
    await openProfile(user);
    await user.click(screen.getByRole("button", { name: "Open results →" }));
    await user.click(screen.getByRole("button", { name: "Resolve unknowns →" }));
    const card = trialCard("Alpha Trial");
    await user.click(within(card).getByRole("button", { name: "Met" }));
    await user.click(within(card).getByRole("button", { name: "Doesn't apply" }));
    await user.click(within(card).getByRole("button", { name: "Save answers" }));
  }

  it("review queue answers update the saved result automatically", async () => {
    const fetch = profileApi();
    const user = userEvent.setup();
    await answerReviewQueue(user);
    const put = fetch.mock.calls.find(([url, o]) => url === "/api/matches/M-1" && o?.method === "PUT");
    expect(JSON.parse(put[1].body)).toEqual({ answers: { "NCT001:2": "met", "NCT001:12": "does_not_apply" } });
    await user.click(tab("Candidate Trials"));
    expect(await screen.findByRole("button", { name: "Saved ✓" })).toBeDisabled();
  });

  it("if the automatic update fails, Candidate Trials offers to retry it", async () => {
    profileApi(() => Promise.resolve(jsonResponse({ detail: "database unavailable" }, 503)));
    const user = userEvent.setup();
    await answerReviewQueue(user);
    await user.click(tab("Candidate Trials"));
    expect(await screen.findByRole("button", { name: "Update saved results" })).toBeEnabled();
  });
});
