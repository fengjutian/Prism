import {describe, expect, it} from "vitest";
import type {Agent, AgentTemplateDetail, AgentTool} from "../../../types";
import {capabilityPlan} from "./AgentCapabilities";
import {taskRoutes} from "../../../pages/workspace/tasks/TaskPreflight";

const agent = {tool_scope: "allowlist", tool_names: ["existing"], skill_names: ["custom"]} as Agent;
const tools = ["existing", "echo", "blocked", "missing"].map(
  (name) =>
    ({
      name,
      enabled: true,
      allowed: name !== "blocked",
      missing_dependencies: name === "missing" ? ["ffmpeg"] : [],
    }) as AgentTool,
);
const template = {
  bundled_tools: ["echo", "blocked", "missing", "absent"],
  bundled_skills: ["custom", "new", "off"],
} as AgentTemplateDetail;
const check = {template, tools, skills: ["custom", "new"]};
describe("agent capability planning", () => {
  it("adds only enabled template tools cleared by policy and installed skills", () => {
    const plan = capabilityPlan(agent, {}, check);
    expect(plan.add).toEqual(["echo"]);
    expect(plan.denied).toEqual(["blocked", "missing"]);
    expect(plan.unavailable).toEqual(["absent"]);
    expect(plan.inactive).toEqual(["off"]);
    expect(plan.extras).toEqual(["new"]);
    expect(capabilityPlan(agent, {tool_names: ["existing", "echo"]}, check).add).toEqual([]);
  });
  it("preserves explicit scope", () => {
    for (const tool_scope of ["none", "all_allowed"] as const)
      expect(capabilityPlan(agent, {tool_scope}, check).add).toEqual([]);
  });
  it("checks only relevant routes and offers a fallback", () => {
    expect(taskRoutes("make-deck", "")).toEqual(["ppt.create", "office.exec"]);
    expect(taskRoutes("", "生成 Excel")).toEqual(["excel.create", "office.exec"]);
    expect(taskRoutes("", "介绍 PPT")).toEqual([]);
  });
});
