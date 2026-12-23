import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {CanvasEdit} from "./CanvasEdit";

it("opens an isolated HTML preview in a dialog and updates it until closed", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const render = (text: string) =>
    act(async () => root.render(<CanvasEdit text={text} part={null} apply={vi.fn()} />));
  try {
    await render("<p>First</p>");
    expect(document.querySelector("iframe")).toBeNull();
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-haspopup="dialog"]')?.click());
    const frame = document.querySelector<HTMLIFrameElement>('[role="dialog"] iframe');
    expect(frame?.getAttribute("sandbox")).toBe("");
    expect(frame?.srcdoc).toContain("<p>First</p>");
    await render("<p>Second</p>");
    expect(frame?.srcdoc).toContain("<p>Second</p>");
    await act(async () => document.querySelector<HTMLButtonElement>(".ui-modal-close")?.click());
    expect(document.querySelector("iframe")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
