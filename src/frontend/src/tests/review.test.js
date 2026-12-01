// unit tests for review.js: the rules that turn a coordinator's review answers into each trial's
// new decision (must agree w check_confirmation() in src/api/matching_api.py), and the queue itself
import { describe, expect, it } from "vitest";

import { answerKey, applyReviews, decide, reviewQueue } from "../review";
import { matchResult } from "./fixtures";

const c = (verdict) => ({ verdict });

describe("decide", () => {
  it("not a match when an exclusion applies", () => {
    expect(decide([c("met")], [c("applies")])).toBe("not_confirmed");
  });
  it("not a match when an inclusion isn't met", () => {
    expect(decide([c("met"), c("not_met")], [])).toBe("not_confirmed");
  });
  it("not a match when no inclusion is met at all", () => {
    expect(decide([c("unknown")], [])).toBe("not_confirmed");
  });
  it("needs review while anything is unknown", () => {
    expect(decide([c("met")], [c("unknown")])).toBe("needs_review");
  });
  it("confirmed when every criterion is resolved in the patient's favour", () => {
    expect(decide([c("met")], [c("does_not_apply")])).toBe("confirmed");
  });
});

describe("applyReviews", () => {
  it("passes null through (no result yet)", () => {
    expect(applyReviews(null, {})).toBeNull();
  });

  it("keeps the model's decisions when there are no answers", () => {
    const r = applyReviews(matchResult(), {});
    expect(r.match.tried.map((t) => t.decision)).toEqual(["needs_review", "confirmed", "not_confirmed"]);
    expect(r.match.tried.every((t) => !t.reviewed)).toBe(true);
    expect(r.match.decision).toBe("needs_review");
  });

  it("answering every unknown favourably confirms the trial", () => {
    const answers = { [answerKey("NCT001", 2)]: "met", [answerKey("NCT001", 12)]: "does_not_apply" };
    const t = applyReviews(matchResult(), answers).match.tried[0];
    expect(t.decision).toBe("confirmed");
    expect(t.reviewed).toBe(true);
    expect(t.exclusion_criteria[1]).toMatchObject({ verdict: "does_not_apply", reviewed: true });
  });

  it("an exclusion that applies rules the trial out", () => {
    const t = applyReviews(matchResult(), { [answerKey("NCT001", 12)]: "applies" }).match.tried[0];
    expect(t.decision).toBe("not_confirmed");
  });

  it("an already-excluded trial stays excluded whatever the answers", () => {
    const t = applyReviews(matchResult(), { [answerKey("NCT003", 5)]: "met" }).match.tried[2];
    expect(t.reviewed).toBe(true);
    expect(t.decision).toBe("not_confirmed");
  });

  it("all top-3 ruled out -> overall decision no_match", () => {
    const answers = { [answerKey("NCT001", 12)]: "applies", [answerKey("NCT002", 3)]: "not_met" };
    expect(applyReviews(matchResult(), answers).match.decision).toBe("no_match");
  });

});

describe("reviewQueue", () => {
  it("lists each top-3 trial w only its unknown criteria, in rank order", () => {
    const q = reviewQueue(matchResult());
    expect(q.map((e) => [e.trial.nct_id, e.rank, e.chosen, e.excluded])).toEqual([
      ["NCT001", 1, true, false],
      ["NCT002", 2, false, false],
      ["NCT003", 3, false, true],
    ]);
    expect(q[0].items.map((i) => [i.criterion_id, i.section])).toEqual([[2, "inclusion"], [12, "exclusion"]]);
    expect(q[1].items).toEqual([]);
    expect(q[2].items.map((i) => i.criterion_id)).toEqual([5]);
  });
});
