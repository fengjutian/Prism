import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import EvaluationsPage from "./EvaluationsPage";

const me = vi.hoisted(() => ({key_id: "eval-tabs", permissions: ["read"]}));
vi.mock("../../../stores/auth", () => ({useAuth: (select: (s: {me: typeof me}) => unknown) => select({me})}));
vi.mock("../../../stores/workspace", () => ({useWorkspace: () => []}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({language: "zh-CN", t: (key: string) => key}),
}));
vi.mock("./SharedEvaluations", () => ({SharedEvaluations: () => null}));

it("切换评测页签保留草稿，后台队列仅对有权限的账号显示", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const click = async (label: string) => {
    const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label);
    expect(button).toBeDefined();
    await act(async () => button?.click());
  };
  try {
    await act(async () => root.render(<EvaluationsPage />));
    expect(host.querySelectorAll('[role="tab"]')).toHaveLength(4);
    expect(host.textContent).not.toContain("后台队列");
    await click("使用示例新建");
    await click("历史报告");
    expect(host.querySelector('[role="tabpanel"]:not([hidden])')?.textContent).toContain("暂无评测报告。");
    await click("本机评测");
    expect(host.querySelector("textarea")?.value).toContain("regression");
    me.permissions.push("write:agents");
    await act(async () => root.render(<EvaluationsPage />));
    await click("后台队列");
    expect(host.querySelector('[aria-selected="true"]')?.textContent).toBe("后台队列");
  } finally {
    me.permissions = ["read"];
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
