import { describe, expect, it } from "vitest";
import type { Gate, ModelConfig } from "./api";
import { BANNER_AFTER_MS, earliestDown, showBanner, unreachableModels, whereToLook } from "./modelReach";

const cfg = (id: number, steps: string[], over: Partial<ModelConfig> = {}): ModelConfig => ({
  id, name: `m${id}`, model_id: "qwen3.5:9b", base_url: "http://100.64.0.2:11434", provider_kind: "openai_compatible",
  provider_label: "Another computer", enabled: true, tested_at_ms: 1, steps, out: null, ...over });

describe("unreachableModels", () => {
  it("warns about the reading model even when the fallback model was never probed (the 2026-11-24 outage)", () => {
    // Config 4 reads postings and is down; config 3 is the fallback and has no gate entry at all.
    const configs = [cfg(4, ["e1", "resume"]), cfg(3, ["fallback"])];
    const gates: Gate = { "4": { up: false, reason: "ConnectTimeout", next_check_ms: 0, down_since_ms: 1000 } };
    expect(unreachableModels(configs, gates).map((u) => u.config.id)).toEqual([4]);
  });

  it("ignores ChatGPT, models no step uses, and turned-off models", () => {
    const down = { up: false, reason: "x", next_check_ms: 0, down_since_ms: 1 };
    const configs = [cfg(2, ["e3"], { provider_kind: "chatgpt", provider_label: "ChatGPT" }), cfg(5, []), cfg(6, ["e1"], { enabled: false })];
    expect(unreachableModels(configs, { "2": down, "5": down, "6": down })).toEqual([]);
  });

  it("ignores models that answer or have not been checked yet", () => {
    const configs = [cfg(1, ["e1"]), cfg(3, ["fallback"])];
    expect(unreachableModels(configs, { "1": { up: true, reason: null, next_check_ms: 0, down_since_ms: null } })).toEqual([]);
  });
});

describe("showBanner", () => {
  const list = (since: number | null) => unreachableModels([cfg(4, ["e1"])], { "4": { up: false, reason: "x", next_check_ms: 0, down_since_ms: since } });

  it("waits an hour from the first failure, so a short blip does not flash across every page", () => {
    expect(showBanner(list(0), BANNER_AFTER_MS - 1)).toBe(false);
    expect(showBanner(list(0), BANNER_AFTER_MS)).toBe(true);
  });

  it("does not show when the time is unknown (an agent without down_since_ms)", () => {
    expect(showBanner(list(null), 10 * BANNER_AFTER_MS)).toBe(false);
  });

  it("counts from the earliest of several down models", () => {
    const gates: Gate = { "3": { up: false, reason: "x", next_check_ms: 0, down_since_ms: 500 }, "4": { up: false, reason: "x", next_check_ms: 0, down_since_ms: 200 } };
    expect(earliestDown(unreachableModels([cfg(3, ["fallback"]), cfg(4, ["e1"])], gates))).toBe(200);
  });
});

describe("whereToLook", () => {
  it("names the other computer or LM Studio by where the model runs", () => {
    expect(whereToLook(list2("Another computer"))).toMatch(/Tailscale/);
    expect(whereToLook(list2("This PC"))).toMatch(/LM Studio/);
  });
});

function list2(label: string) {
  return unreachableModels([cfg(1, ["e1"], { provider_label: label })], { "1": { up: false, reason: "x", next_check_ms: 0, down_since_ms: 1 } });
}
