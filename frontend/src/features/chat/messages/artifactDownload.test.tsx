// @vitest-environment jsdom
import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import {Markdown} from "./markdown";

const mocks = vi.hoisted(() => ({
  artifact: vi.fn(),
  download: vi.fn(),
  setError: vi.fn(),
  setNotice: vi.fn(),
  clearNotice: vi.fn(),
}));
vi.mock("../../../api", () => ({api: {artifact: mocks.artifact}, downloadArtifact: mocks.download}));
vi.mock("../../../stores/ui", () => ({useUi: {getState: () => mocks}}));
vi.mock("../../../preferences/Preferences", () => ({usePreferences: () => ({t: (key: string) => key})}));

it("downloads a protected PPT through the API and reports cancellation or failure", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  const root = createRoot(host);
  const id = "11223344-aaaa-1111-bbbb-123456789abc";
  const path = `/api/v1/artifacts/${id}/download`;
  try {
    await act(async () =>
      root.render(<Markdown content={`[PPT](${path}) [external](https://example.org${path})`} />),
    );
    expect(host.querySelectorAll("a")).toHaveLength(1);
    expect(host.querySelector("a")?.href).toBe("https://example.org" + path);
    const click = () =>
      act(async () => {
        host.querySelector("button")?.click();
      });
    mocks.artifact.mockResolvedValue({path: "data/report.pptx"});
    mocks.download
      .mockResolvedValueOnce("report.pptx")
      .mockResolvedValueOnce(null)
      .mockRejectedValueOnce(new Error("403"));
    await click();
    expect(mocks.artifact).toHaveBeenCalledWith(id);
    expect(mocks.download).toHaveBeenCalledWith(id, "report.pptx");
    expect(mocks.setNotice).toHaveBeenLastCalledWith("已保存至 {0}");
    await click();
    expect(mocks.setNotice).toHaveBeenLastCalledWith("已取消");
    await click();
    expect(mocks.setError).toHaveBeenCalledWith(expect.stringContaining("403"));
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});
