/**
 * 工作流 DSL ↔ 画布图的转换层。
 *
 * **为什么单独一个文件。** 画布最难的不是拖拽，是「图」和「DSL」两套形状的对齐：
 * DSL 用 `then` / `else` 糖表示分支出边，用 `next` 表示默认出边；
 * 画布只有「节点 + 边 + 端口」。这段转换一旦写错，用户在画布上排的图
 * 和存进库的 spec 就是两回事——而且校验期不一定报错（糖展开后可能恰好合法）。
 * 所以把它抽成**纯函数**：不碰 React、不碰 DOM，输入 spec 输出图，反之亦然，
 * 可以直接单测。
 *
 * **转换的不变量。**
 *
 * 1. **端口**。DSL 里只有 `branch` 节点有条件出边（端口 `true` / `false`），
 *    其它节点的出边没有端口。画布用 `sourceHandle` 表达端口，
 *    非分支节点统一用 `out`（后端 `dsl.DEFAULT_PORT` 也是这个值）。
 * 2. **边不重复**。DSL 允许 `next` 与显式 `edges` 同时存在，但那是「糖 + 显式」，
 *    展开后会有两条一样的边。转换出去时只保留 `edges` 表；
 *    转回来时，分支的 `true` / `false` 边**还原成 `then` / `else` 糖**，
 *    非分支的边**还原成 `next` 糖**——这样存进库的 spec 保持和手写的一样可读。
 * 3. **位置不丢**。节点坐标存在 spec 的 `position` 字段里（画布专用，
 *    后端 `dsl.py` 不认识它、也不校验它，但 `to_dict()` 会原样带过去）。
 *    位置属于「编辑器状态」，不是「执行语义」，所以不单独建表。
 */

export type NodeKind =
  | "agent"
  | "tool"
  | "branch"
  | "loop"
  | "approval"
  | "noop"
  | "script"
  | "http"
  | "form"
  | "delay"
  | "subflow";

export const NODE_KINDS: NodeKind[] = [
  "agent",
  "tool",
  "branch",
  "loop",
  "approval",
  "noop",
  "script",
  "http",
  "form",
  "delay",
  "subflow",
];

/** 非分支节点的默认出边端口（与后端 `dsl.DEFAULT_PORT` 一致）。 */
export const DEFAULT_PORT = "out";
/** 分支节点的两个条件端口。 */
export const PORT_TRUE = "true";
export const PORT_FALSE = "false";

/** 画布上的一个节点。`data` 里放的是 DSL 节点的原始 spec（去掉 id/kind/position）。 */
export interface CanvasNode {
  id: string;
  type: "workflow";
  position: {x: number; y: number};
  data: {
    kind: NodeKind;
    /** 节点自己的配置字段：agent 名、prompt、when、ask…… */
    spec: Record<string, unknown>;
  };
}

/** 画布上的一条边。`sourceHandle` 就是 DSL 的 `port`。 */
export interface CanvasEdge {
  id: string;
  source: string;
  target: string;
  sourceHandle: string;
  targetHandle: string;
  label?: string;
  /** 分支的 true/false 边用不同颜色画，跟 mermaid 的语义对齐。 */
  branchPort?: string;
}

export interface CanvasGraph {
  nodes: CanvasNode[];
  edges: CanvasEdge[];
}

const BRANCH_KINDS: NodeKind[] = ["branch"];

export function isBranchKind(kind: string): boolean {
  return BRANCH_KINDS.includes(kind as NodeKind);
}

/** 节点在画布上的一行说明，用于节点卡片标题。 */
export function nodeTitle(kind: string, spec: Record<string, unknown>): string {
  const target =
    spec.agent ??
    spec.tool ??
    spec.ask ??
    spec.when ??
    spec.url ??
    spec.workflow ??
    (spec.seconds !== undefined ? `${spec.seconds}s` : undefined);
  if (typeof target === "string" && target.trim()) return `${kind}: ${target}`;
  return kind;
}

function readPosition(raw: Record<string, unknown>): {x: number; y: number} {
  const pos = raw.position;
  if (pos && typeof pos === "object" && !Array.isArray(pos)) {
    const {x, y} = pos as {x?: unknown; y?: unknown};
    if (typeof x === "number" && typeof y === "number") return {x, y};
  }
  return {x: 0, y: 0};
}

/**
 * 把 DSL spec 变成画布图。
 *
 * **只认 `edges` 表，不认 `next` / `then` / `else` 糖。** 糖是「写起来省事」的
 * 表达，落库前会被 `dsl.to_dict()` 展开成边表；库里存的永远是展开后的形状。
 * 但如果用户直接在 JSON 编辑器里写了糖（还没过一遍后端），这里要能读懂——
 * 所以这里**补做一次糖展开**，与后端 `dsl._build_edges` 的语义保持一致。
 */
export function specToGraph(spec: Record<string, unknown>): CanvasGraph {
  const rawNodes = Array.isArray(spec.nodes) ? spec.nodes : [];
  const nodes: CanvasNode[] = [];
  // 糖（next / then / else）不属于节点配置，但要参与建边。
  // 先取出来再从 spec 里删掉——顺序反了，糖就丢了。
  const sugar = new Map<string, {next: string[]; then: string[]; else: string[]}>();

  for (const raw of rawNodes) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const node = raw as Record<string, unknown>;
    const id = typeof node.id === "string" ? node.id : "";
    const kind = typeof node.kind === "string" ? node.kind : "noop";
    if (!id) continue;
    const {position: positionRaw, ...rest} = node;
    const specFields: Record<string, unknown> = {...rest};
    sugar.set(id, {
      next: asIdList(specFields.next),
      then: asIdList(specFields.then),
      else: asIdList(specFields.else),
    });
    delete specFields.position;
    delete specFields.next;
    delete specFields.then;
    delete specFields.else;
    nodes.push({
      id,
      type: "workflow",
      position: readPosition(node),
      data: {kind: (NODE_KINDS.includes(kind as NodeKind) ? kind : "noop") as NodeKind, spec: specFields},
    });
  }

  const edges: CanvasEdge[] = [];
  const pushEdge = (source: string, target: string, port: string | undefined) => {
    if (!source || !target) return;
    if (
      edges.some(
        (edge) =>
          edge.source === source && edge.target === target && edge.sourceHandle === (port ?? DEFAULT_PORT),
      )
    )
      return;
    edges.push({
      id: `${source}->${target}:${port ?? DEFAULT_PORT}`,
      source,
      target,
      sourceHandle: port ?? DEFAULT_PORT,
      targetHandle: "in",
      ...(port ? {branchPort: port, label: port} : {}),
    });
  };

  const rawEdges = Array.isArray(spec.edges) ? spec.edges : [];
  for (const raw of rawEdges) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const edge = raw as Record<string, unknown>;
    const source = typeof edge.from === "string" ? edge.from : "";
    const target = typeof edge.to === "string" ? edge.to : "";
    const port = edge.port === PORT_TRUE || edge.port === PORT_FALSE ? String(edge.port) : undefined;
    pushEdge(source, target, port);
  }

  // 糖展开：与后端 `dsl._build_edges` 同语义（后端先读显式 edges，再补糖）。
  for (const node of nodes) {
    const kind = node.data.kind;
    const nodeSugar = sugar.get(node.id);
    if (!nodeSugar) continue;
    for (const target of nodeSugar.next) {
      pushEdge(node.id, target, undefined);
    }
    if (kind === "branch") {
      for (const target of nodeSugar.then) pushEdge(node.id, target, PORT_TRUE);
      for (const target of nodeSugar.else) pushEdge(node.id, target, PORT_FALSE);
    }
  }

  return {nodes, edges};
}

function asIdList(value: unknown): string[] {
  if (typeof value === "string") return value.trim() ? [value] : [];
  if (Array.isArray(value)) return value.filter((item): item is string => typeof item === "string");
  return [];
}
/**
 * 把画布图还原成 DSL spec。
 *
 * **边还原成糖**：分支的 `true` / `false` 边写成 `then` / `else`，
 * 其它节点的出边写成 `next`。这样存进库的 spec 和手写 YAML 一样可读，
 * 也和后端 `to_dict()` 展开后的形状等价。
 *
 * **位置写回 `position`**：它是编辑器状态，后端不解释，但会原样存下来，
 * 下次打开画布时位置还在。
 */
export function graphToSpec(
  graph: CanvasGraph,
  name: string,
  output?: Record<string, unknown>,
): Record<string, unknown> {
  const nodes = graph.nodes.map((node) => {
    const entry: Record<string, unknown> = {id: node.id, kind: node.data.kind};
    for (const [key, value] of Object.entries(node.data.spec)) entry[key] = value;
    entry.position = {x: node.position.x, y: node.position.y};
    return entry;
  });

  const defaultEdges: {from: string; to: string}[] = [];
  const branchThen: Record<string, string[]> = {};
  const branchElse: Record<string, string[]> = {};
  const branchIds = new Set(graph.nodes.filter((node) => node.data.kind === "branch").map((node) => node.id));

  for (const edge of graph.edges) {
    if (branchIds.has(edge.source)) {
      const port = edge.sourceHandle;
      const bucket = port === PORT_TRUE ? branchThen : port === PORT_FALSE ? branchElse : null;
      if (bucket) {
        const list = bucket[edge.source] ?? [];
        list.push(edge.target);
        bucket[edge.source] = list;
      }
      // 分支的出边只认 true/false 端口；其它端口（如误连的 out）直接忽略，
      // 否则后端校验会报「分支节点的出边必须写在 then / else 里」。
      continue;
    }
    defaultEdges.push({from: edge.source, to: edge.target});
  }

  // 同一个源节点的默认出边合并成一条 `next`（DSL 的 next 接受 id 列表）。
  const nextBySource = new Map<string, string[]>();
  for (const edge of defaultEdges) {
    const list = nextBySource.get(edge.from) ?? [];
    list.push(edge.to);
    nextBySource.set(edge.from, list);
  }

  for (const node of nodes) {
    const id = String(node.id);
    const targets = nextBySource.get(id);
    if (targets && targets.length) node.next = targets.length === 1 ? targets[0] : targets;
    if (branchThen[id]?.length) node.then = branchThen[id].length === 1 ? branchThen[id][0] : branchThen[id];
    if (branchElse[id]?.length) node.else = branchElse[id].length === 1 ? branchElse[id][0] : branchElse[id];
  }

  const spec: Record<string, unknown> = {name, nodes};
  if (output && Object.keys(output).length) spec.output = output;
  return spec;
}

/**
 * 新建一个空节点时给的默认配置——保证在画布上新建就能通过后端校验。
 *
 * **默认的 agent 名是占位符，不是真实 Agent。** 后端 `dsl._validate_node`
 * 只检查「agent 字段非空」，不检查这个 Agent 存不存在；真正查 Agent 的是
 * 运行时（`nodes._resolve_agent`）。所以填一个编出来的名字能存进库，
 * 却要等到跑起来才报 `agent_not_found`——这种「保存成功、运行失败」最费时间。
 * 画布因此优先让用户从下拉里选真实 Agent（见 `WorkflowCanvas` 的 agents 参数），
 * 这里只作为没有可用 Agent 时的兜底。
 */
export function defaultSpecFor(kind: NodeKind, agentName?: string): Record<string, unknown> {
  switch (kind) {
    case "agent":
      return {agent: agentName?.trim() || "writer", prompt: "{{input.topic}}"};
    case "tool":
      return {tool: "current_time", input: {}};
    case "branch":
      return {when: "{{input.count}} > 0"};
    case "loop":
      return {
        over: "{{input.items}}",
        max: 10,
        step: {kind: "agent", agent: agentName?.trim() || "writer", prompt: "处理 {{item}}"},
      };
    case "approval":
      return {ask: "确认继续？"};
    case "script":
      return {code: "print(1)", runtime: "python"};
    case "http":
      return {method: "GET", url: "https://example.com", timeout_seconds: 10};
    case "form":
      return {ask: "请填写", fields: [{name: "value", label: "内容", type: "text", required: true}]};
    case "delay":
      return {seconds: 60};
    case "subflow":
      return {workflow: "workflow-name", input: {}};
    case "noop":
      return {};
  }
}

/** 新建节点的 id：同一张图里不能重号（后端会拒）。 */
export function nextNodeId(kind: NodeKind, existing: string[]): string {
  const used = new Set(existing);
  for (let i = 1; ; i++) {
    const candidate = `${kind}${i}`;
    if (!used.has(candidate)) return candidate;
  }
}

/**
 * 画布上的**本地**连线检查。
 *
 * 这不是后端校验的替代品——后端才是权威（它还查环、查引用、查 kind 合法性）。
 * 这里只拦两类**画布上立刻能看出来、且存下去必然 422** 的错：
 * 连到自己（自环）、重复连同一条边。
 * 其余的交给「校验」按钮打后端。
 */
export function localGraphIssues(graph: CanvasGraph): string[] {
  const issues: string[] = [];
  for (const edge of graph.edges) {
    if (edge.source === edge.target) issues.push(`节点 ${edge.source} 连到了自己`);
  }
  const seen = new Set<string>();
  for (const edge of graph.edges) {
    const key = `${edge.source}->${edge.target}:${edge.sourceHandle}`;
    if (seen.has(key)) issues.push(`重复的连线：${edge.source} → ${edge.target}`);
    seen.add(key);
  }
  // 分支必须至少有一条 then / else 出边，否则后端报「至少要有一条出边」。
  for (const node of graph.nodes) {
    if (node.data.kind !== "branch") continue;
    const has = graph.edges.some(
      (edge) =>
        edge.source === node.id && (edge.sourceHandle === PORT_TRUE || edge.sourceHandle === PORT_FALSE),
    );
    if (!has) issues.push(`分支节点 ${node.id} 没有条件出边`);
  }
  return issues;
}
