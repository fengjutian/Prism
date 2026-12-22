import {expect, it, vi} from "vitest";
import {prepareDirectoryAccess} from "./prepareDirectoryAccess";

const invoke = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({invoke}));
vi.mock("../../desktop/runtime", () => ({isTauri: () => true}));

it("授予或更改权限时使用已有目录或默认 .prism，不弹出选择框", async () => {
  expect(await prepareDirectoryAccess("a", "edit", "deny")).toBe(true);
  expect(await prepareDirectoryAccess("a", "read", "read")).toBe(true);
  expect(invoke).not.toHaveBeenCalled();
  invoke.mockResolvedValueOnce("C:/.prism").mockResolvedValueOnce("D:/work");
  expect(await prepareDirectoryAccess("a", "deny", "edit")).toBe(true);
  expect(invoke).toHaveBeenCalledWith("ensure_agent_work_directory", {agentId: "a"});
  expect(await prepareDirectoryAccess("a", "read", "edit")).toBe(true);
});
