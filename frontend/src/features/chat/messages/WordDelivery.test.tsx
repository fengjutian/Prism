import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {RunFiles} from "./RunEvidence";

vi.mock("../../artifact-center/studio/WordStudioButton", () => ({WordStudioButton: () => null}));
vi.mock("../../artifact-center/word/preview/WordPreview", () => ({
  WordPreview: ({id, allPages}: {id: string; allPages: boolean}) => (
    <div data-document={id} data-pages={allPages} />
  ),
}));
vi.mock("../../../preferences/Preferences", () => ({usePreferences: () => ({t: (s: string) => s})}));

it("opens all pages of the exact document behind a rendered image and shows generation time", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  const root = createRoot(host);
  const doc = {
    tool: "word.finalize",
    status: "succeeded",
    completedAt: Date.parse("2026-12-31T08:33:52Z"),
    renderer: "",
    errorCode: "",
    errorMessage: "",
    result: {artifact_id: "source", filename: "report.docx"},
  };
  const image = {
    ...doc,
    tool: "word.render",
    sourceDocumentId: "source",
    result: {artifact_id: "png", filename: "word-render.png"},
  };
  try {
    await act(async () =>
      root.render(
        <RunFiles results={[doc, image, {...doc, result: {artifact_id: "other", filename: "other.docx"}}]} />,
      ),
    );
    expect(host.querySelector("time")?.dateTime).toBe("2026-12-31T08:33:52.000Z");
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="预览完整文档"]')?.click());
    expect(document.querySelector('[data-document="source"][data-pages="true"]')).toBeTruthy();
  } finally {
    await act(async () => root.unmount());
  }
});
