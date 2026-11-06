import { describe, expect, it } from "vitest";
import type { Item } from "./api";
import { guessFactType } from "./pages/Answer";
import { stillConfirmed } from "./pages/Profile";

describe("guessFactType", () => {
  it("routes Company N's misread lines to the right fact, not the model's wrong type", () => {
    expect(guessFactType("Remote in Eastern US (required)", "work_authorization")).toBe("residency");
    expect(guessFactType("Located in US, eastern timezone (remote)", "work_authorization")).toBe("residency");
    expect(guessFactType("US Time (Eastern): Friday - Tuesday, 8A - 5P", "work_authorization")).toBe("availability");
    expect(guessFactType("Participate in an on-call rotation as needed.", "work_authorization")).toBe("availability");
    expect(guessFactType("This role includes rotating weekend support coverage", "work_authorization")).toBe("availability");
  });
  it("falls back to the model's type", () => {
    expect(guessFactType("Must hold a valid CDL", "license")).toBe("license");
  });
});

describe("stillConfirmed", () => {
  // Kevin, 2026-11-05: "confirm it button not working". It was confirming; saving the same fact again then
  // showed "not confirmed" and the Confirm button though the agent had kept the confirmation.
  const fact = (status: string) => ({ id: 70, kind: "eligibility", status } as unknown as Item);
  it("keeps a confirmed item confirmed when the save did not clear it", () => {
    expect(stillConfirmed(fact("verified"), { verification_cleared: false })).toBe(true);
  });
  it("asks again when the save changed what it says", () => {
    expect(stillConfirmed(fact("verified"), { verification_cleared: true })).toBe(false);
  });
  it("asks for an item that was never confirmed", () => {
    expect(stillConfirmed(fact("self_reported"), { verification_cleared: false })).toBe(false);
  });
});
