import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import RunLogPayloadEditor from "./RunLogPayloadEditor";

const editor = vi.hoisted(() => ({focus: vi.fn(), trigger: vi.fn()}));
vi.mock("@shared/editor/monaco", () => ({}));
vi.mock("monaco-editor/esm/vs/editor/contrib/find/browser/findController.js", () => ({}));
vi.mock("monaco-editor/esm/vs/editor/contrib/folding/browser/folding.js", () => ({}));
vi.mock("monaco-editor/esm/vs/language/json/monaco.contribution.js", () => ({}));
vi.mock("../../preferences/Preferences", () => ({
  usePreferences: () => ({isDark: true, t: (key: string) => key}),
}));
vi.mock("../../stores/ui", () => ({useUi: () => vi.fn()}));
vi.mock("@prism/ui", async (original) => {
  const {useEffect} = await import("react");
  return {
    ...(await original<typeof import("@prism/ui")>()),
    MonacoEditor: ({onMount, ...props}: {onMount: (instance: typeof editor) => void; loading?: unknown}) => {
      useEffect(() => onMount(editor), [onMount]);
      return <output>{JSON.stringify({...props, loading: undefined})}</output>;
    },
  };
});

it("opens read-only JSON and routes search to Monaco", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  const root = createRoot(host);
  const value = JSON.stringify({type: "completed"}, null, 2);
  try {
    await act(async () => root.render(<RunLogPayloadEditor value={value} />));
    expect(JSON.parse(host.querySelector("output")!.textContent!)).toMatchObject({
      language: "json",
      value,
      theme: "vs-dark",
      options: {readOnly: true, folding: true, wordWrap: "on"},
    });
    await act(async () => host.querySelector("button")!.click());
    expect(editor.trigger).toHaveBeenCalledWith("toolbar", "actions.find", null);
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});
