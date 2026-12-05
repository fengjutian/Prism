import {describe, expect, it} from "vitest";
import {workflowMentionsAgent} from "./WorkflowsPanel";

describe("工作流与 Agent 的关联判断", () => {
  const names = new Set(["writer", "agent-1"]);

  it("按名称或 id 匹配顶层 agent 节点", () => {
    expect(workflowMentionsAgent({nodes: [{kind: "agent", agent: "writer"}]}, names)).toBe(true);
    expect(workflowMentionsAgent({nodes: [{kind: "agent", agent: "agent-1"}]}, names)).toBe(true);
  });

  it("loop 的 step 里引用也算", () => {
    const spec = {nodes: [{kind: "loop", step: {kind: "agent", agent: "writer"}}]};
    expect(workflowMentionsAgent(spec as Record<string, unknown>, names)).toBe(true);
  });

  it("别的 Agent 不算", () => {
    expect(workflowMentionsAgent({nodes: [{kind: "agent", agent: "reviewer"}]}, names)).toBe(false);
  });

  it("字符串里出现 agent 名字不算引用", () => {
    expect(workflowMentionsAgent({nodes: [{kind: "noop", prompt: "让 writer 写"}]}, names)).toBe(false);
  });

  it("循环引用不会无限递归", () => {
    const spec: {nodes: unknown[]; self?: unknown} = {nodes: []};
    spec.self = spec;
    expect(workflowMentionsAgent(spec as Record<string, unknown>, names)).toBe(false);
  });
});
