import {describe, expect, it} from "vitest";
import {buildCompositionGraph} from "./AgentCompositionGraph";
import type {Agent, AgentTool} from "../../types";

const agent: Agent = {
  id: "agent-1",
  name: "写作助手",
  description: "",
  system_prompt: "p",
  model: "gpt-4o-mini",
  supports_image_input: false,
  skill_names: ["outline", "polish"],
  secret_names: ["TOKEN"],
  welcome_message: "欢迎",
  quick_prompts: [{title: "润色", prompt: "润色这段"}],
  avatar_sha256: null,
  avatar_content_type: null,
  avatar_updated_at: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const draft = {
  model: "gpt-4o-mini",
  system_prompt: "你是写作助手\n保持简洁",
  skill_names: ["outline", "polish"],
  secret_names: ["TOKEN"],
  welcome_message: "欢迎",
  quick_prompts: [{title: "润色"}, {title: "拆解"}],
};

const tools: AgentTool[] = [
  {name: "echo", description: "", execution_type: "builtin", enabled: true, allowed: true, reason: ""},
  {name: "run_python", description: "", execution_type: "executor", enabled: true, allowed: true, reason: ""},
  {name: "blocked", description: "", execution_type: "builtin", enabled: true, allowed: false, reason: ""},
  {name: "disabled", description: "", execution_type: "builtin", enabled: false, allowed: true, reason: ""},
];

function dataOf(nodes: ReturnType<typeof buildCompositionGraph>["nodes"], id: string) {
  return nodes.find((node) => node.id === id)?.data as unknown as {
    value: string;
    detail?: string;
    count?: number;
    section?: string;
  };
}

describe("Agent 组成图", () => {
  it("根节点 + 六类配置，边从 Agent 指向每一类", () => {
    const {nodes, edges} = buildCompositionGraph(agent, draft, tools);
    expect(nodes.map((node) => node.id)).toEqual([
      "agent",
      "model",
      "prompt",
      "skills",
      "tools",
      "secrets",
      "quick",
    ]);
    expect(edges).toHaveLength(6);
    expect(edges.every((edge) => edge.source === "agent")).toBe(true);
  });

  it("只统计已放行且启用的工具", () => {
    const {nodes} = buildCompositionGraph(agent, draft, tools);
    const toolsNode = dataOf(nodes, "tools");
    expect(toolsNode.value).toBe("2 个已放行");
    expect(toolsNode.detail).toContain("echo");
    expect(toolsNode.detail).toContain("run_python");
  });

  it("提示词节点显示字符数与首行", () => {
    const {nodes} = buildCompositionGraph(agent, draft, tools);
    const prompt = dataOf(nodes, "prompt");
    expect(prompt.value).toBe(`${draft.system_prompt.length} 字符`);
    expect(prompt.detail).toBe("你是写作助手");
  });

  it("每个分类节点带跳转分区", () => {
    const {nodes} = buildCompositionGraph(agent, draft, tools);
    expect(dataOf(nodes, "model").section).toBe("prompt");
    expect(dataOf(nodes, "skills").section).toBe("capabilities");
    expect(dataOf(nodes, "tools").section).toBe("tools");
    expect(dataOf(nodes, "quick").section).toBe("identity");
  });

  it("工具清单没到手时不谎报「0 个已放行」", () => {
    const loading = buildCompositionGraph(agent, draft, [], "loading");
    expect(dataOf(loading.nodes, "tools").value).toBe("加载中");
    expect(dataOf(loading.nodes, "tools").count).toBeUndefined();

    const failed = buildCompositionGraph(agent, draft, [], "error");
    expect(dataOf(failed.nodes, "tools").value).toBe("加载失败");
    expect(dataOf(failed.nodes, "tools").count).toBeUndefined();
  });

  it("工具清单加载失败时也不画上一个 Agent 的工具名", () => {
    const {nodes} = buildCompositionGraph(agent, draft, tools, "error");
    const toolsNode = dataOf(nodes, "tools");
    expect(toolsNode.value).toBe("加载失败");
    expect(toolsNode.detail).toBeUndefined();
  });
});
