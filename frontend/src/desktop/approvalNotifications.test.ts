import {expect, it, vi} from "vitest";
import {notifyApprovalResponse, notifyPendingApproval} from "./approvalNotifications";

const {invoke, isTauri} = vi.hoisted(() => ({
  invoke: vi.fn().mockResolvedValue(undefined),
  isTauri: vi.fn().mockReturnValue(true),
}));
vi.mock("@tauri-apps/api/core", () => ({invoke}));
vi.mock("./runtime", () => ({isTauri}));
vi.mock("../preferences/translator", () => ({tr: (text: string) => text}));

it("notifies once per approval step and labels questions separately", async () => {
  const question = {approval_id: "question", tool: "ask_user_question", status: "waiting_approval"};
  notifyPendingApproval(question);
  expect(notifyApprovalResponse(question)).toBe(question);
  notifyApprovalResponse({...question, approval_id: "approval", tool: "file.write", step: 2});
  notifyApprovalResponse({...question, approval_id: "approval", tool: "file.write", step: 3});
  await vi.dynamicImportSettled();
  expect(invoke.mock.calls.map(([, payload]) => payload.title)).toEqual([
    "Prism · Agent 等你回答",
    "Prism · 工具待审批",
    "Prism · 工具待审批",
  ]);
  expect(invoke.mock.calls.every(([command]) => command === "show_approval_notification")).toBe(true);
});

it("does not send native notifications in a browser", async () => {
  invoke.mockClear();
  isTauri.mockReturnValue(false);
  notifyPendingApproval({approval_id: "browser"});
  await vi.dynamicImportSettled();
  expect(invoke).not.toHaveBeenCalled();
});
