import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import * as transport from "../../client/transport";
import {PreferencesProvider} from "../../preferences/Preferences";
import type {Agent} from "../../types";
import {GroundingConsole} from "./GroundingConsole";

it("loads incidents in incidents mode and the selected agent's quality history in quality mode", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const container = document.createElement("div");
  const root = createRoot(container);
  const date = "2026-01-01T00:00:00Z";
  const request = vi.spyOn(transport, "request").mockImplementation(async (path) =>
    String(path).includes("/grounding/incidents")
      ? [{run_id: "run-123", status: "open", revision: 1, outcome: "rejected", created_at: date}]
      : String(path).includes("/grounding/quality/")
        ? [
            {
              version_id: "version123",
              date,
              metrics: {hallucination_rate: 0.04},
              failed: ["hallucination_rate"],
              counts: {claims: 100, tasks: 20},
            },
          ]
        : [],
  );
  const agents = [{id: "agent1", name: "A"} as Agent];
  const onError = vi.fn();
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <GroundingConsole key="incidents" agents={agents} onError={onError} mode="incidents" active />
        </PreferencesProvider>,
      ),
    );
    expect(container.textContent).toContain("run-123");
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <GroundingConsole key="quality" agents={agents} onError={onError} mode="quality" active />
        </PreferencesProvider>,
      ),
    );
    expect(request).toHaveBeenLastCalledWith("/grounding/quality/agent1?offset=0");
    expect(container.textContent).toContain("4.00%");
    expect(container.textContent).not.toContain("run-123");
    expect(onError).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    request.mockRestore();
    vi.unstubAllGlobals();
  }
});
