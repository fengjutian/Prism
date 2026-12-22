import {expect, it, vi} from "vitest";
import {prepareDirectoryAccess} from "./prepareDirectoryAccess";

const invoke = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({invoke}));
vi.mock("../../desktop/runtime", () => ({isTauri: () => true}));

it("仅在授予或更改目录访问权限时选择目录，取消则停止保存", async () => {
  expect(await prepareDirectoryAccess("a", "edit", "deny")).toBe(true);
  expect(await prepareDirectoryAccess("a", "read", "read")).toBe(true);
  expect(invoke).not.toHaveBeenCalled();
  invoke.mockResolvedValueOnce(null).mockResolvedValueOnce("D:/work");
  expect(await prepareDirectoryAccess("a", "deny", "edit")).toBe(false);
  expect(invoke).toHaveBeenCalledWith("choose_agent_work_directory", {agentId: "a"});
  expect(await prepareDirectoryAccess("a", "read", "edit")).toBe(true);
});
