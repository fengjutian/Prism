import {act} from "react";
import {createRoot} from "react-dom/client";
import {renderToStaticMarkup} from "react-dom/server";
import {MemoryRouter} from "react-router-dom";
import {afterEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {readRetryWait} from "../../../client/runProgress";
import {collectTimings, RunFiles, RunNotice} from "./RunEvidence";

vi.mock("../composer/WorkspaceFileEditor", () => ({
  default: ({value}: {value: string}) => <pre>{value}</pre>,
}));

it("distinguishes a Word outline from the latest chapter draft", () => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const draft = {
    tool: "word.create_report",
    status: "succeeded",
    renderer: "",
    completedAt: 1,
    errorCode: "",
    errorMessage: "",
    result: {artifact_id: "outline", filename: "word-create_report.docx"},
  };
  const chapter = {
    ...draft,
    tool: "word.write_chapter",
    result: {
      artifact_id: "new",
      filename: "word-write_chapter.docx",
      validation: {chapter_count: 4, pending: [2, 3, 4]},
    },
  };
  const render = (results: (typeof draft)[]) =>
    renderToStaticMarkup(
      <MemoryRouter>
        <PreferencesProvider>
          <RunFiles results={results} />
        </PreferencesProvider>
      </MemoryRouter>,
    );
  const outline = render([draft]);
  expect(outline).toContain("正文尚未写入");
  expect(outline).toContain('aria-label="打开工作台"');
  const written = render([draft, chapter]);
  expect(written).toContain("已写入 1/4 章");
  expect(written).not.toContain("word-create_report.docx");
});

it.each([
  ["svg", "download", ".run-svg-preview img"],
  ["PDF", "download", "iframe.run-file-preview"],
  ["pptx", "download?preview_pdf=true", "iframe.run-file-preview"],
  ["png", "content", "img.run-file-preview"],
  ["md", "download", "<h1>审批</h1>"],
  ["MARKDOWN", "download", "<h1>审批</h1>"],
  ["html", "download", "<h2>审批</h2>"],
  ["HTM", "download", "<h2>审批</h2>"],
])("previews %s and releases its object URL", async (extension, endpoint, selector) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const markup = selector.startsWith("<");
  const source = markup
    ? extension.toLowerCase().startsWith("m")
      ? "# 审批\n\n|项目|状态|\n|---|---|\n|A|完成|\n\n```html\n<b>示例</b>\n```"
      : '<html><body><h2 onclick="bad()">审批</h2><script>bad()</script><img src="https://example.invalid/image"></body></html>'
    : '<svg xmlns="http://www.w3.org/2000/svg"><text>审批</text></svg>';
  const request = vi
    .fn()
    .mockResolvedValue(
      new Response(source, extension === "pptx" ? {headers: {"Content-Type": "application/pdf"}} : {}),
    );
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
                result: {artifact_id: "v/4", filename: `visio-render.${extension}`},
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
      expect.stringContaining(`/artifacts/v%2F4/${endpoint}`),
      expect.anything(),
    );
    expect(document.querySelector(".run-svg-preview pre")?.textContent).toBe(
      extension === "svg" ? source : undefined,
    );
    if (markup) {
      const frame = document.querySelector<HTMLIFrameElement>("iframe.run-file-preview");
      expect(frame?.getAttribute("sandbox")).toBe("");
      expect(frame?.srcdoc).toContain(selector);
      expect(frame?.srcdoc).toContain("default-src 'none'");
      expect(frame?.srcdoc).not.toMatch(/onclick|<script|example\.invalid/);
      if (extension.toLowerCase().startsWith("m")) expect(frame?.srcdoc).toContain("<table>");
      const button = Array.from(document.querySelectorAll("button")).find((b) => b.textContent === "源码");
      expect(button).toBeTruthy();
      await act(async () => button?.click());
      expect(document.querySelector("pre")?.textContent).toBe(source);
    } else expect(document.querySelector(selector)?.getAttribute("src")).toBe("blob:preview");
  } finally {
    act(() => root.unmount());
    host.remove();
  }
  if (markup) expect(revoke).not.toHaveBeenCalled();
  else expect(revoke).toHaveBeenCalledWith("blob:preview");
});

it("shows the latest deck with earlier outputs folded", () => {
  vi.stubGlobal("matchMedia", () => ({matches: false}));
  const entries = ["ppt-create.pptx", "ppt-set_notes.pptx", "ppt-set_notes.pptx", "summary.pdf"].map(
    (filename, index) => ({
      tool: "ppt.set_notes",
      status: "succeeded",
      renderer: "",
      completedAt: index,
      errorCode: "",
      errorMessage: "",
      result: {filename, artifact_id: String(index), source_artifact_id: index === 1 ? "0" : undefined},
    }),
  );
  const html = renderToStaticMarkup(
    <PreferencesProvider>
      <RunFiles results={entries} />
    </PreferencesProvider>,
  );
  expect(html).not.toContain("ppt-create.pptx");
  expect(html.match(/>ppt-set_notes\.pptx</g)).toHaveLength(1);
  expect(html).toContain("summary.pdf");
  expect(html).toContain('aria-expanded="false"');
});

it("folds long run notices and leaves short messages visible", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const message = "details ".repeat(40);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <RunNotice message={message} />
          <RunNotice message="short" />
        </PreferencesProvider>,
      ),
    );
    const button = host.querySelector("button")!;
    expect(host.textContent).toContain("short");
    expect(button.getAttribute("aria-expanded")).toBe("false");
    await act(async () => button.click());
    expect(host.textContent).toContain(message);
    await act(async () => button.click());
    expect(button.getAttribute("aria-expanded")).toBe("false");
  } finally {
    act(() => root.unmount());
    host.remove();
  }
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
  expect(html.match(/>plan\.vsdx</g)).toHaveLength(1);
  expect(html).not.toContain("bad.vsdx");
  const svg = {...file, result: {artifact_id: "svg", filename: "plan.SVG"}};
  const actions = renderToStaticMarkup(
    <PreferencesProvider>
      <RunFiles results={[file, svg, svg]} />
    </PreferencesProvider>,
  );
  expect(actions.match(/>plan\.SVG</g)).toHaveLength(1);
  expect(actions.match(/>plan\.vsdx</g)).toHaveLength(1);
  expect(actions.match(/<button /g)).toHaveLength(3);
});
