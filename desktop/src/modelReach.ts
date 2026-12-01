// Which local AI models that JobForge's steps depend on are unreachable right now, and since when.
//
// Every local config a step uses counts (reading postings e1, matching e3, resume, fallback), not only the fallback:
// Status used to check the fallback config alone, so when the reading config (another computer over Tailscale)
// went down on 2026-11-24 no warning showed for 7 days. The fallback config was never even probed, because no job
// got far enough to need it. ChatGPT configs are left out here: while one is out its steps run on the fallback,
// and Status explains that separately (SPEC D18).
import type { Gate, ModelConfig } from "./api";

// How long a model must stay unreachable before the banner shows on every page. Status lists it at once; the
// banner waits so a short blip (the other computer sleeping a few minutes) doesn't flash across the window.
export const BANNER_AFTER_MS = 60 * 60 * 1000;

export type Unreachable = { config: ModelConfig; downSinceMs: number | null };

export function unreachableModels(configs: ModelConfig[], gates: Gate): Unreachable[] {
  return configs
    .filter((c) => c.provider_kind === "openai_compatible" && c.enabled && c.steps.length > 0)
    .filter((c) => gates[String(c.id)]?.up === false)
    .map((c) => ({ config: c, downSinceMs: gates[String(c.id)]?.down_since_ms ?? null }));
}

// The earliest time any of them was first found down (null when none, or when no time is known).
export function earliestDown(list: Unreachable[]): number | null {
  const times = list.map((u) => u.downSinceMs).filter((t): t is number => t !== null);
  return times.length ? Math.min(...times) : null;
}

export function showBanner(list: Unreachable[], nowMs: number): boolean {
  const since = earliestDown(list);
  return since !== null && nowMs - since >= BANNER_AFTER_MS;
}

// What to check, in plain words, by where the model runs.
export function whereToLook(list: Unreachable[]): string {
  const other = list.some((u) => u.config.provider_label === "Another computer");
  const here = list.some((u) => u.config.provider_label !== "Another computer");
  const parts = [];
  if (other) parts.push("that the other computer is awake, signed in to Tailscale, and its model server is running");
  if (here) parts.push("that LM Studio is open with its server started");
  return `Check ${parts.join(", and ")}.`;
}
