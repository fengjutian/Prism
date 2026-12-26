import "@xyflow/react/dist/style.css";
import {Tooltip} from "@prism/ui";
import {useMemo} from "react";
import {
  Background,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  type NodeTypes,
} from "@prism/ui";
import {Bot, Cpu, KeyRound, ListChecks, MessageSquareText, Sparkles, Wrench} from "lucide-react";
import {usePreferences} from "../../preferences/Preferences";
import {tr} from "../../preferences/translator";
import type {Agent, AgentTool} from "../../types";
import "./compositionGraph.css";

/**
 * Agent 组成图：只读的关系视图。
 *
 * **语义**：一条边 = 「Agent 引用 / 启用右侧这一项」。节点是 Agent 的配置项，
 * 不是执行步骤——执行顺序归工作流画布，这里回答的是「这个 Agent 由什么组成」。
 *
 * 图直接读**当前草稿**（模型 / 提示词 / 技能 / 凭据 / 快捷提示），因此改完还没保存
 * 也能先看到结构变化；工具来自已保存的策略（`GET /agents/{id}/tools`），
 * 因为工具授权不在 Agent 配置里。
 */

export interface CompositionDraft {
  model: string;
  system_prompt: string;
  skill_names: string[];
  secret_names: string[];
  welcome_message: string;
  quick_prompts: {title: string}[];
}

export interface CompositionNodeData extends Record<string, unknown> {
  role: "agent" | "model" | "prompt" | "skills" | "tools" | "secrets" | "quick";
  title: string;
  value: string;
  detail?: string;
  /** 点击节点要跳到的 Studio 分区。 */
  section?: string;
  count?: number;
}

const NODE_TYPES: NodeTypes = {
  composition: CompositionNode,
};

function CompositionNode({data, selected}: NodeProps) {
  const node = data as unknown as CompositionNodeData;
  const Icon = iconFor(node.role);
  return (
    <div className={`composition-node is-${node.role}${selected ? " is-selected" : ""}`}>
      {node.role !== "agent" && (
        <Handle type="target" position={Position.Left} className="composition-handle" />
      )}
      <span className="composition-node-icon" aria-hidden="true">
        <Icon size={16} />
      </span>
      <span className="composition-node-copy">
        <strong>{node.title}</strong>
        <span>{node.value}</span>
        {node.detail && (
          <Tooltip title={node.detail}>
            <small>{node.detail}</small>
          </Tooltip>
        )}
      </span>
      {node.role === "agent" && (
        <Handle type="source" position={Position.Right} className="composition-handle" />
      )}
    </div>
  );
}

function iconFor(role: CompositionNodeData["role"]) {
  switch (role) {
    case "agent":
      return Bot;
    case "model":
      return Cpu;
    case "prompt":
      return MessageSquareText;
    case "skills":
      return Sparkles;
    case "tools":
      return Wrench;
    case "secrets":
      return KeyRound;
    case "quick":
      return ListChecks;
  }
}

/**
 * 工具清单在图里的状态。
 *
 * 工具来自**已保存的策略**（`GET /agents/{id}/tools`），是异步拿到的：
 * 没拿到时如果照常按 0 个渲染，图上就会写下一句假话——「这个 Agent 没有工具」，
 * 而真实情况可能是「还没查到」或「查失败了」。所以这里把三种状态都画出来。
 */
export type CompositionToolsState = "ready" | "loading" | "error";

export function buildCompositionGraph(
  agent: Agent,
  draft: CompositionDraft,
  tools: AgentTool[],
  toolsState: CompositionToolsState = "ready",
): {nodes: Node[]; edges: Edge[]} {
  const allowedTools = tools.filter((tool) => tool.allowed && tool.enabled);
  const toolsNode: CompositionNodeData =
    toolsState === "loading"
      ? {role: "tools", title: tr("工具"), section: "tools", value: tr("加载中")}
      : toolsState === "error"
        ? {role: "tools", title: tr("工具"), section: "tools", value: tr("加载失败")}
        : {
            role: "tools",
            title: tr("工具"),
            section: "tools",
            count: allowedTools.length,
            value: tr("{0} 个已放行", allowedTools.length),
            detail:
              allowedTools
                .slice(0, 3)
                .map((tool) => tool.name)
                .join(tr("、")) || tr("没有已放行工具"),
          };
  const categories: CompositionNodeData[] = [
    {
      role: "model",
      title: tr("模型"),
      value: draft.model || tr("未设置"),
      section: "prompt",
    },
    {
      role: "prompt",
      title: tr("系统提示词"),
      section: "prompt",
      value: tr("{0} 字符", draft.system_prompt.length),
      detail: firstLine(draft.system_prompt),
    },
    {
      role: "skills",
      title: tr("技能"),
      section: "capabilities",
      count: draft.skill_names.length,
      value: tr("{0} 个", draft.skill_names.length),
      detail: draft.skill_names.slice(0, 3).join(tr("、")) || tr("未绑定"),
    },
    toolsNode,
    {
      role: "secrets",
      title: tr("凭据"),
      section: "capabilities",
      count: draft.secret_names.length,
      value: tr("{0} 个", draft.secret_names.length),
      detail: draft.secret_names.slice(0, 3).join(tr("、")) || tr("未绑定"),
    },
    {
      role: "quick",
      title: tr("快捷提示"),
      section: "identity",
      count: draft.quick_prompts.length,
      value: tr("{0} 条", draft.quick_prompts.length),
      detail:
        draft.quick_prompts
          .slice(0, 3)
          .map((item) => item.title)
          .filter(Boolean)
          .join(tr("、")) || tr("未配置"),
    },
  ];

  const root: CompositionNodeData = {
    role: "agent",
    title: agent.name,
    value: draft.model || agent.model,
    detail: firstLine(agent.description ?? "") || agent.id,
  };

  const nodes: Node[] = [
    {
      id: "agent",
      type: "composition",
      position: {x: 0, y: 250},
      data: root,
      draggable: false,
    },
    ...categories.map((category, index) => ({
      id: category.role,
      type: "composition",
      position: {x: 360, y: -30 + index * 112},
      data: category,
      draggable: false,
    })),
  ];
  const edges: Edge[] = categories.map((category) => ({
    id: `agent-${category.role}`,
    source: "agent",
    target: category.role,
    type: "smoothstep",
    animated: false,
    style: {stroke: "var(--line)"},
  }));
  return {nodes, edges};
}

function firstLine(text: string): string {
  const line = text.trim().split(/\r?\n/, 1)[0] ?? "";
  return line.length > 42 ? `${line.slice(0, 42)}…` : line;
}

export function AgentCompositionGraph({
  agent,
  draft,
  tools,
  toolsState = "ready",
  onOpenSection,
}: {
  agent: Agent;
  draft: CompositionDraft;
  tools: AgentTool[];
  toolsState?: CompositionToolsState;
  onOpenSection?: (section: string) => void;
}) {
  const {language} = usePreferences();
  // biome-ignore lint/correctness/useExhaustiveDependencies: language refreshes translated node labels.
  const graph = useMemo(
    () => buildCompositionGraph(agent, draft, tools, toolsState),
    [agent, draft, tools, toolsState, language],
  );

  return (
    <div className="composition-graph">
      <ReactFlow
        nodes={graph.nodes}
        edges={graph.edges}
        nodeTypes={NODE_TYPES}
        nodesDraggable={false}
        nodesConnectable={false}
        edgesFocusable={false}
        fitView
        fitViewOptions={{padding: 0.2}}
        minZoom={0.4}
        maxZoom={1.4}
        proOptions={{hideAttribution: false}}
        onNodeClick={(_event, node) => {
          const section = (node.data as unknown as CompositionNodeData).section;
          if (section) onOpenSection?.(section);
        }}
      >
        <Background gap={18} />
        <Controls showInteractive={false} />
        <MiniMap
          position="bottom-right"
          pannable
          zoomable
          nodeColor={(node) => (node.id === "agent" ? "var(--accent)" : "var(--accent-soft)")}
          nodeStrokeColor="var(--accent)"
          nodeStrokeWidth={2}
          maskColor="color-mix(in srgb, var(--muted) 18%, transparent)"
        />
      </ReactFlow>
    </div>
  );
}
