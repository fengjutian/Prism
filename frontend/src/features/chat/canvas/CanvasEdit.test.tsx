import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {CanvasEdit, previewDocument} from "./CanvasEdit";

vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));

it("formats Markdown and line breaks while keeping preview content inert", () => {
  const html = previewDocument(
    "第一行\n第二行\n\n1. **重点**\n2. [说明](https://example.com)\n\n<script>bad()</script>",
  );
  expect(html).toMatch(/第一行<br>\s*第二行/);
  expect(html).toContain("<ol>");
  expect(html).toContain("<li><strong>重点</strong></li>");
  expect(html).toContain("<li>说明</li>");
  expect(html).not.toMatch(/<script|href=|\*\*/);
});

it("keeps explicit HTML formatting independent from document styles", () => {
  const html = previewDocument("示例\n```html\n<p>**原样**</p>\n```");
  expect(html).toContain("<p>**原样**</p>");
  expect(html).not.toContain("46em");
});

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
