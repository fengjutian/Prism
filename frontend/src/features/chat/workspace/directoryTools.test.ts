import {describe, expect, it} from "vitest";
import type {AgentCapabilityReadiness} from "../../../types";
import {directoryToolAccess} from "./directoryTools";

function readiness(overrides: Partial<AgentCapabilityReadiness> = {}): AgentCapabilityReadiness {
  return {
    status: "ready",
    active_skills: [],
    missing_skills: [],
    disabled_skills: [],
    available_tools: [],
    denied_tools: [],
    unavailable_tools: [],
    missing_secrets: [],
    tool_scope: "all_enabled",
    ...overrides,
  };
}

describe("目录类工具能力判断", () => {
  it("授权失效时目录工具都在 denied：可以重新授权，但不能当作已授权展示", () => {
    expect(
      directoryToolAccess(
        readiness({
          denied_tools: ["local_directory.read", "local_directory.create", "workspace.preview.start"],
        }),
      ),
    ).toEqual({canAuthorize: true, authorized: false});
  });

  it("目录工具可用时既展示工作目录，也允许重新选择", () => {
    expect(
      directoryToolAccess(
        readiness({
          available_tools: ["local_directory.read", "local_directory.create"],
        }),
      ),
    ).toEqual({canAuthorize: true, authorized: true});
  });

  it("没有目录类工具时既不能授权，也不展示工作目录", () => {
    expect(
      directoryToolAccess(
        readiness({
          available_tools: ["web_search", "browser.navigate"],
          denied_tools: ["echo"],
        }),
      ),
    ).toEqual({canAuthorize: false, authorized: false});
  });
});
