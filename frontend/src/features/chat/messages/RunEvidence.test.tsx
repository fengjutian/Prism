import {renderToStaticMarkup} from "react-dom/server";
import {afterEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {readRetryWait} from "../../../client/runProgress";
import {collectTimings, RunFiles} from "./RunEvidence";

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
