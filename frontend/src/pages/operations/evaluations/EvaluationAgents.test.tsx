import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {request} from "../../../client/transport";
import {EvaluationAgents} from "./EvaluationAgents";

vi.mock("../../../client/transport", () => ({request: vi.fn()}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({language: "zh-CN", t: (key: string) => key}),
}));

it("only cleans confirmed evaluation rows and keeps failed selections", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const api = vi.mocked(request);
  const items = ["a", "b", "c"].map((id) => ({
    id,
    name: `case-${id}`,
    source: id === "c" ? "standard" : "eval",
    updated_at: "2026-12-24",
  }));
  api
    .mockResolvedValueOnce({items, total: 3})
    .mockResolvedValueOnce(undefined)
    .mockRejectedValueOnce(new Error());
  const click = async (text: string) => {
    const button = Array.from(document.querySelectorAll("button")).find((b) => b.textContent === text);
    expect(button).toBeDefined();
    await act(async () => button?.click());
  };
  try {
    await act(async () => root.render(<EvaluationAgents writable={false} />));
    expect(host.textContent).toContain("case-a");
    expect(host.textContent).not.toContain("case-c");
    expect(host.querySelector("input")).toBeNull();
    await act(async () => root.render(<EvaluationAgents writable />));
    await act(async () => host.querySelector("input")?.click());
    await click("清理所选 ({0})");
    expect(api).toHaveBeenCalledTimes(1);
    await click("确认删除");
    expect(api).toHaveBeenCalledWith("/agents/a?eval_only=true", {method: "DELETE"});
    expect(api).toHaveBeenCalledTimes(3);
    expect(host.textContent).not.toContain("case-a");
    expect(host.textContent).toContain("case-b");
    expect(host.querySelector("input")?.checked).toBe(true);
    expect(host.querySelector('[role="alert"]')).toBeTruthy();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
