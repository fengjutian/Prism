import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {RunFiles} from "./RunEvidence";
import {runDeliverables} from "./runDeliverables";

const ready = {passed: true, delivery_status: "ready", revision_pages: []};
const draft = {passed: false, delivery_status: "draft", revision_pages: [20]};
function file(id: string, stamp: string, validation: unknown, tool = "ppt.create_deck") {
  return {
    tool,
    status: "succeeded",
    completedAt: 0,
    errorMessage: "",
    renderer: "",
    errorCode: "",
    result: {artifact_id: id, filename: "团队培训_2026-12-30_" + stamp + ".pptx", validation},
  };
}

it("keeps only the accepted artifact visible and puts the preview and four drafts behind one toggle", () => {
  const preview = {
    ...file("image", "", null, "ppt.ai_review"),
    result: {artifact_id: "image", filename: "ppt-ai_review.png"},
  };
  const entries = [
    file("a", "1323", draft),
    preview,
    file("b", "1324", draft),
    file("c", "1325", draft),
    file("d", "1325", draft),
    file("e", "1326", ready),
    file("e", "1326", undefined, "send_file_to_user"),
  ];
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    act(() =>
      root.render(
        <PreferencesProvider>
          <RunFiles results={entries} />
        </PreferencesProvider>,
      ),
    );
    expect(host.querySelectorAll(".run-attachment")).toHaveLength(1);
    expect(host.textContent).toContain("正式版");
    expect(host.textContent).toContain("1326.pptx");
    expect(host.textContent).toContain("查看中间版本（5）");
    act(() => host.querySelector<HTMLElement>("[aria-expanded]")!.click());
    expect(host.querySelectorAll(".run-attachment")).toHaveLength(6);
    expect(host.querySelectorAll('[data-delivery="draft"]')).toHaveLength(4);
    expect(host.querySelectorAll('[data-delivery="preview"]')).toHaveLength(1);
  } finally {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  }
});

it("does not promote the newest draft, test copy or unverified file", () => {
  const test = file("test", "132603", ready);
  test.result.filename = "测试稿_2026-12-30_132603.pptx";
  const unknown = file("x", "132604", undefined);
  unknown.result.filename = "团队培训_正式版_2026-12-30_132604.pptx";
  const files = runDeliverables([file("a", "1325", draft), test, unknown]);
  expect(files.filter((f) => !f.hidden).map((f) => f.role)).toEqual(["draft"]);
  expect(files.some((f) => f.role === "final")).toBe(false);
  const mixed = runDeliverables([
    file("a", "1325", ready),
    file("b", "1326", ready),
    file("c", "1327", draft),
  ]);
  expect(mixed.filter((f) => !f.hidden).map((f) => f.id)).toEqual(["b"]);
});

it("binds a later failed check to its own artifact", () => {
  const validation = {...file("x", "", null, "ppt.validate"), result: {validated_artifact_id: "b", ...draft}};
  const list = runDeliverables([file("a", "1325", ready), file("b", "1326", ready), validation]);
  expect(list.filter((f) => !f.hidden).map((f) => f.id)).toEqual(["a"]);
});
