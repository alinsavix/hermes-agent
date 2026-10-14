// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiMocks = vi.hoisted(() => ({
  getConfig: vi.fn(),
  getAnalytics: vi.fn(),
}));

vi.mock("@/lib/api", () => ({ api: apiMocks }));
vi.mock("@/contexts/usePageHeader", () => ({
  usePageHeader: () => ({ setAfterTitle: vi.fn(), setEnd: vi.fn() }),
}));
vi.mock("@/plugins", () => ({ PluginSlot: () => null }));
vi.mock("@nous-research/ui/ui/components/stats", () => ({
  Stats: ({ items }: { items: Array<{ label: string; value: string }> }) => (
    <div>{items.map((item) => `${item.label}: ${item.value}`).join(" | ")}</div>
  ),
}));
vi.mock("@/i18n", () => ({
  useI18n: () => ({
    t: {
      analytics: {
        dailyTokenUsage: "Daily token usage", input: "Input", output: "Output", total: "Total",
        dailyBreakdown: "Daily breakdown", date: "Date", totalTokens: "Total tokens",
        perModelBreakdown: "Per-model breakdown", tokens: "Tokens", topSkills: "Top skills",
        skill: "Skill", loads: "Loads", edits: "Edits", lastUsed: "Last used",
      },
      sessions: { title: "Sessions" },
      common: { refresh: "Refresh" },
    },
  }),
}));

let container: HTMLDivElement;
let root: Root;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function waitFor(condition: () => boolean, timeoutMs = 5_000) {
  const started = Date.now();
  while (!condition()) {
    if (Date.now() - started > timeoutMs) throw new Error("waitFor: condition never became true");
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  }
}

beforeEach(() => {
  for (const fn of Object.values(apiMocks)) fn.mockReset();
  apiMocks.getConfig.mockResolvedValue({ dashboard: { show_token_analytics: true } });
  vi.stubGlobal("ResizeObserver", class { disconnect() {} observe() {} unobserve() {} });
  vi.stubGlobal("matchMedia", () => ({ addEventListener() {}, matches: false, media: "", removeEventListener() {} }));
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
  vi.unstubAllGlobals();
});

describe("AnalyticsPage daily prompt input", () => {
  it("includes cached reads and writes in the displayed daily input", async () => {
    apiMocks.getAnalytics.mockResolvedValue({
      daily: [{
        day: "2026-10-07", sessions: 1, api_calls: 1, input_tokens: 144,
        cache_read_tokens: 1_542_790, cache_write_tokens: 276_796,
        output_tokens: 4_814, reasoning_tokens: 0, estimated_cost: 0, actual_cost: 0,
      }],
      by_model: [], by_task: [], skills: { top_skills: [] }, tools: [], period_days: 7,
      totals: {
        total_input: 144, total_cache_read: 1_542_790, total_cache_write: 276_796,
        total_output: 4_814, total_reasoning: 0, total_estimated_cost: 0,
        total_actual_cost: 0, total_sessions: 1, total_api_calls: 1, total_prompt_input: 1_819_730,
      },
    });
    const { default: AnalyticsPage } = await import("./AnalyticsPage");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => root.render(<AnalyticsPage />));
    await waitFor(() => container.textContent?.includes("Daily breakdown") === true);

    expect(container.textContent).toContain("1.8M");
    expect(container.textContent).not.toContain("144");
  });
});
