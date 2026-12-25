import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {WorkflowsPanel} from "./WorkflowsPanel";

const runWorkflow = vi.hoisted(() => vi.fn());
vi.mock("../../api", () => ({
  api: {
    workflowTemplates: async () => ({
      items: [
        {
          id: "site-batch",
          name: "Batch",
          parameters: ["agent", "pages"],
          sample_input: {agent: "", pages: ["index.html"]},
          spec: {
            nodes: [{id: "pages", kind: "loop", step: {tool: "site.responsive", agent: "{{input.agent}}"}}],
          },
        },
      ],
    }),
    workflowDefinitions: async () => ({
      items: ["first", "second"].map((name) => ({
        id: name,
        spec: {nodes: [{id: "pages", kind: "loop", step: {tool: "site.responsive", agent: "bound"}}]},
        name,
        enabled: true,
        version: 1,
        updated_at: "2026-01-01T00:00:00Z",
      })),
    }),
    workflowDiagram: async () => ({
      mermaid: 'flowchart TD\n n_a(["Review\n{{draft.text}}"])\n n_b("Done")\n n_a --> n_b',
    }),
    workflowExecutions: async () => ({items: []}),
    workflowExecution: async () => ({id: "exec", status: "succeeded", step: 1, nodes: []}),
    runWorkflow,
  },
}));
vi.mock("../../preferences/Preferences", async () => {
  const {translatorFor} = await import("../../preferences/translator");
  return {usePreferences: () => ({language: "en", t: translatorFor("en")})};
});

it("opens a run dialog for the clicked definition and only submits confirmed JSON", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  runWorkflow.mockResolvedValue({id: "exec"});
  const click = async (selector: string) => {
    await act(async () => document.querySelector<HTMLElement>(selector)!.click());
  };
  const input = async (value: string) => {
    const field = document.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field, value);
      field.dispatchEvent(new Event("input", {bubbles: true}));
    });
  };
  try {
    await act(async () => root.render(<WorkflowsPanel agents={[]} onError={vi.fn()} />));
    const tabs = host.querySelectorAll<HTMLElement>('[role="tab"]');
    const history = Array.from(tabs).find((tab) => tab.textContent === "Run history");
    expect(history).toBeDefined();
    await act(async () => history!.click());
    const panel = host.querySelector('[role="tabpanel"]:not([hidden])');
    expect(panel?.textContent).toContain("No executions yet.");
    expect(panel?.textContent).not.toContain("Run once");
    expect(panel?.querySelector("textarea")).toBeNull();
    expect(panel?.textContent).not.toContain("flowchart TD");
    await click(".workflow-history-toolbar .ui-button");
    const diagram = document.querySelector('[role="dialog"]')!;
    const visible = () => diagram.querySelector('[role="tabpanel"]:not([hidden])');
    expect(visible()?.querySelector("pre")).toBeNull();
    await click("#tab-workflow-source");
    expect(visible()?.querySelector("pre")?.textContent).toContain("Review\n{{draft.text}}");
    await click("#tab-workflow-preview");
    await act(async () => {
      await import("beautiful-mermaid");
    });
    const svg = decodeURIComponent(visible()?.querySelector("img")?.src ?? "");
    expect(svg).toContain("<svg");
    expect(svg).toContain("{{draft.text}}");
    expect(svg).not.toContain("@import");
    await click(".ui-modal-close");
    await act(async () => tabs[0].click());
    await click(".workflow-run");
    expect(
      JSON.parse(document.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea')!.value),
    ).toEqual({pages: ["index.html"]});
    await click(".ui-modal-close");
    await act(async () => host.querySelectorAll<HTMLButtonElement>(".workflow-run")[1].click());
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("second");
    await input("[]");
    await click(".ui-modal-foot .ui-button-primary");
    expect(document.querySelector('[role="dialog"] [role="alert"]')).toBeTruthy();
    expect(runWorkflow).not.toHaveBeenCalled();
    await input('{"topic":"demo"}');
    await click(".ui-modal-foot .ui-button-primary");
    expect(runWorkflow).toHaveBeenCalledExactlyOnceWith("second", {topic: "demo"});
    expect(document.querySelector('[role="dialog"] textarea')).toBeNull();
    expect(document.querySelector('[role="dialog"]')).toBeTruthy();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
