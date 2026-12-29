import {act} from "react";
import {createRoot} from "react-dom/client";
import {renderToStaticMarkup} from "react-dom/server";
import {afterEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {readRetryWait} from "../../../client/runProgress";
import {collectTimings, RunFiles} from "./RunEvidence";

vi.mock("../composer/WorkspaceFileEditor", () => ({
  default: ({value}: {value: string}) => <pre>{value}</pre>,
}));

it("loads SVG through download and shows both the source and the isolated image", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const source = '<svg xmlns="http://www.w3.org/2000/svg"><text>审批</text></svg>';
  const request = vi.fn().mockResolvedValue(new Response(source));
  vi.stubGlobal("fetch", request);
  const revoke = vi.fn();
  vi.stubGlobal(
    "URL",
    class extends URL {
      static override createObjectURL = vi.fn(() => "blob:preview");
      static override revokeObjectURL = revoke;
    },
  );
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunFiles
            results={[
              {
                tool: "visio.render",
                status: "succeeded",
                result: {artifact_id: "v/4", filename: "visio-render.svg"},
                renderer: "",
                completedAt: 0,
                errorCode: "",
                errorMessage: "",
              },
            ]}
          />
        </PreferencesProvider>,
      ),
    );
    await act(async () => host.querySelector("button")!.click());
    expect(request).toHaveBeenCalledWith(
      expect.stringContaining("/artifacts/v%2F4/download"),
      expect.anything(),
    );
    expect(document.querySelector(".run-svg-preview pre")?.textContent).toBe(source);
    expect(document.querySelector(".run-svg-preview img")?.getAttribute("src")).toBe("blob:preview");
  } finally {
    act(() => root.unmount());
    host.remove();
  }
  expect(revoke).toHaveBeenCalledWith("blob:preview");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

it("aggregates tool time per turn and keeps retries across pages", () => {
  const event = (type: string, iteration: number, duration_ms: number): RunEvent => ({
    id: "e",
    run_id: "r",
    seq: 1,
    created_at: "",
    type,
    payload: {iteration, duration_ms, reason: "timeout"},
  });
  const page = collectTimings([event("model.retry_wait", 1, 0), event("model.response", 1, 512)]);
  const rows = collectTimings(
    [event("tool.result", 1, 13), event("tool.result", 1, 9), event("model.response", 2, 8)],
    page,
  );
  expect(rows.get(1)).toEqual({model: 512, tools: 22, retries: ["timeout"]});
  expect(rows.get(2)?.model).toBe(8);
  expect(readRetryWait({kind: "timeout", until_ms: 1})?.kind).toBe("timeout");
});

it("keeps the successful artifact when a later check fails", () => {
  vi.stubGlobal("matchMedia", () => ({matches: false}));
  const file = {
    tool: "visio.create",
    status: "succeeded",
    result: {artifact_id: "a", filename: "plan.vsdx"},
    renderer: "",
    completedAt: 0,
    errorCode: "",
    errorMessage: "",
  };
  const html = renderToStaticMarkup(
    <PreferencesProvider>
      <RunFiles
        results={[file, file, {...file, status: "failed", result: {artifact_id: "b", filename: "bad.vsdx"}}]}
      />
    </PreferencesProvider>,
  );
  expect(html.match(/plan\.vsdx/g)).toHaveLength(1);
  expect(html).not.toContain("bad.vsdx");
  const svg = {...file, result: {artifact_id: "svg", filename: "plan.SVG"}};
  const actions = renderToStaticMarkup(
    <PreferencesProvider>
      <RunFiles results={[file, svg, svg]} />
    </PreferencesProvider>,
  );
  expect(actions.match(/plan\.SVG/g)).toHaveLength(2);
  expect(actions.match(/plan\.vsdx/g)).toHaveLength(1);
});
