import {expect, it} from "vitest";
import type {Agent, AgentTool} from "../../../types";
import {diagnose} from "./toolPlan";

const agent = {tool_scope: "allowlist", tool_names: ["ok", "gone", "blocked"]} as Agent;
function row(name: string, extra: Partial<AgentTool> = {}): AgentTool {
  return {
    name,
    enabled: true,
    allowed: true,
    reason: "",
    description: "",
    execution_type: "builtin",
    ...extra,
  };
}
it("separates binding repairs from grants and protected failures", () => {
  const tools = [
    row("ok", {requires_approval: true}),
    row("new"),
    row("deny", {allowed: false}),
    row("blocked", {allowed: false, policy_blocked: true}),
    row("off", {enabled: false}),
    row("dep", {missing_dependencies: ["key"]}),
  ];
  const rows = diagnose(
    agent,
    tools,
    tools.map((t) => t.name),
  );
  expect(rows.filter((r) => r.bindable).map((r) => r.name)).toEqual(["new"]);
  expect(rows.filter((r) => r.grantable).map((r) => r.name)).toEqual(["deny"]);
  expect(rows.filter((r) => r.available).map((r) => r.name)).toEqual(["ok"]);
  expect(rows.find((r) => r.name === "gone")?.missing).toBe(true);
  expect(rows.find((r) => r.name === "ok")?.approval).toBe(true);
});
it("checks all registered tools without truncation and respects disabled scope", () => {
  const tools = Array.from({length: 120}, (_, i) => row(String(i)));
  expect(diagnose({...agent, tool_scope: "all_allowed"}, tools, []).filter((r) => r.available)).toHaveLength(
    120,
  );
  expect(
    diagnose({...agent, tool_scope: "none"}, [row("ok", {allowed: false})], []).some(
      (r) => r.grantable || r.available || r.bindable,
    ),
  ).toBe(false);
});
