import "@xyflow/react/dist/style.css";
import {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  Panel,
  useReactFlow,
  type Node,
  type Edge,
  type OnConnect,
  type Connection,
  type NodeTypes,
  type NodeMouseHandler,
} from "@prism/ui";
import {Alert, Button, Card, FormItem, Input, Select, Inline, Tag} from "@prism/ui";
import {Plus, Save, Trash2 as DeleteOutlined, Wand2} from "lucide-react";
import {usePreferences} from "../../preferences/Preferences";
import WorkflowNodeCard from "./WorkflowNodeCard";
import {
  specToGraph,
  graphToSpec,
  defaultSpecFor,
  nextNodeId,
  localGraphIssues,
  NODE_KINDS,
  DEFAULT_PORT,
  PORT_TRUE,
  PORT_FALSE,
  type CanvasGraph,
  type NodeKind,
} from "./workflowGraph";
import "./workflowCanvas.css";

/**
 * 工作流拖拽画布。
 *
 * **它不是 DSL 编辑器的替代品，是同一条数据的另一个入口。**
 * 画布和 JSON 编辑器读写的是同一份 spec：画布存的是「糖」形态的 spec
 * （见 `graphToSpec`），后端 `dsl.load()` 会展开成边表再执行。
 * 两条路互相同步：画布保存后 JSON 里就是同样一份定义，反之亦然。
 *
 * **为什么画布不自己校验。** 后端才是权威（它查环、查引用、查 kind 合法性、
 * 查分支端口）。画布只做本地拦截（自环、重复边、无出边的分支），
 * 其余交给「校验」按钮打后端——避免前后端两套规则各说各话。
 */

const nodeTypes: NodeTypes = {workflow: WorkflowNodeCard};

const KIND_LABEL: Record<NodeKind, string> = {
  agent: "Agent（调 Agent）",
  tool: "工具（走策略与审计）",
  branch: "分支（条件）",
  loop: "循环（迭代）",
  approval: "审批（挂起等人）",
  script: "脚本（隔离执行器）",
  http: "HTTP（出网请求）",
  form: "表单（挂起等人填）",
  delay: "延时（到点续跑）",
  subflow: "子流程（调用另一条）",
  noop: "空操作（汇聚点）",
};

const KIND_HINT: Record<NodeKind, string> = {
  agent: "agent 填 Agent 名称或 id，prompt 里用 {{input.x}} 引用输入。",
  tool: "tool 填注册过的工具名。工具节点受同一套策略与审计约束。",
  branch: "when 写条件表达式；「是 / 否」两条边分别对应 then / else。",
  loop: "over 写要迭代的集合，或 times 写次数；step 是循环体（agent / tool / noop）。",
  approval: "ask 写审批提示。节点会挂起运行，等人批准或拒绝。",
  script: "code 写 Python，在隔离执行器里跑，默认需要审批。",
  http: "url 支持模板；默认拒绝私网/环回，不跟随跳转。headers / body 可在 JSON 里写。",
  form: "ask 写说明；fields 是字段数组（name/label/type/required）。运行会挂起等提交。",
  delay: "seconds 写等待秒数，或 until 写 ISO 时间；到点由后台续跑。",
  subflow: "workflow 写另一条工作流的名称或 id；input 作为子流程输入。",
  noop: "不做任何事，通常用作汇聚点。",
};

/** 把画布图的边还原成 React Flow 的 Edge（需要 marker 等展示属性）。 */
function toFlowEdges(graph: CanvasGraph): Edge[] {
  return graph.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    sourceHandle: edge.sourceHandle,
    targetHandle: edge.targetHandle,
    label: edge.branchPort === "true" ? "是" : edge.branchPort === "false" ? "否" : undefined,
    animated: false,
    className: edge.branchPort ? `wf-edge wf-edge-${edge.branchPort}` : "wf-edge",
    style:
      edge.branchPort === "true"
        ? {stroke: "var(--accent)"}
        : edge.branchPort === "false"
          ? {stroke: "var(--danger)"}
          : undefined,
  }));
}

function toFlowNodes(graph: CanvasGraph): Node[] {
  return graph.nodes.map((node) => ({
    id: node.id,
    type: "workflow",
    position: node.position,
    data: {kind: node.data.kind, spec: node.data.spec},
  }));
}

/** 画布内部：需要 `useReactFlow`，所以必须包在 `ReactFlowProvider` 里。 */
function CanvasInner({
  initialSpec,
  agents,
  onDirty,
  onSave,
  onValidate,
  busy,
}: {
  initialSpec: Record<string, unknown>;
  agents: {id: string; name: string}[];
  onDirty: (dirty: boolean) => void;
  onSave: (spec: Record<string, unknown>) => void;
  onValidate: (spec: Record<string, unknown>) => void;
  busy: boolean;
}) {
  const initialGraph = useMemo(() => specToGraph(initialSpec), [initialSpec]);
  const [nodes, setNodes] = useState<Node[]>(() => toFlowNodes(initialGraph));
  const [edges, setEdges] = useState<Edge[]>(() => toFlowEdges(initialGraph));
  const [selectedId, setSelectedId] = useState<string>("");
  const {t} = usePreferences();
  const [name, setName] = useState(() => String(initialSpec.name ?? t("未命名工作流")));
  const {screenToFlowPosition} = useReactFlow();
  const wrapRef = useRef<HTMLDivElement | null>(null);

  // 外部换了定义（选了另一条）就把画布重置。key 由父组件控制更稳，
  // 但这里也做一次兜底：spec 引用变了就重新装载。
  const specRef = useRef(initialSpec);
  useEffect(() => {
    if (specRef.current === initialSpec) return;
    specRef.current = initialSpec;
    const graph = specToGraph(initialSpec);
    setNodes(toFlowNodes(graph));
    setEdges(toFlowEdges(graph));
    setName(String(initialSpec.name ?? t("未命名工作流")));
    setSelectedId("");
    onDirty(false);
  }, [initialSpec, onDirty, t]);

  const graph: CanvasGraph = useMemo(
    () => ({
      nodes: nodes.map((node) => ({
        id: node.id,
        type: "workflow",
        position: node.position,
        data: {
          kind: (node.data as {kind: NodeKind}).kind,
          spec: (node.data as {spec: Record<string, unknown>}).spec,
        },
      })),
      edges: edges.map((edge) => ({
        id: edge.id,
        source: edge.source,
        target: edge.target,
        sourceHandle: edge.sourceHandle ?? DEFAULT_PORT,
        targetHandle: edge.targetHandle ?? "in",
        branchPort:
          edge.sourceHandle === PORT_TRUE
            ? PORT_TRUE
            : edge.sourceHandle === PORT_FALSE
              ? PORT_FALSE
              : undefined,
      })),
    }),
    [nodes, edges],
  );

  const issues = useMemo(() => localGraphIssues(graph), [graph]);
  const selected = useMemo(() => nodes.find((node) => node.id === selectedId) ?? null, [nodes, selectedId]);

  const onConnect = useCallback<OnConnect>((connection: Connection) => {
    const source = connection.source;
    const target = connection.target;
    if (!source || !target) return;
    // 自环在这里就拦掉：后端会拒，而且画布上自己连自己一眼就是错的。
    if (source === target) return;
    setEdges((prev) => {
      const handle = connection.sourceHandle ?? DEFAULT_PORT;
      if (
        prev.some((edge) => edge.source === source && edge.target === target && edge.sourceHandle === handle)
      )
        return prev;
      const id = `${source}->${target}:${handle}`;
      const branchPort = handle === PORT_TRUE ? PORT_TRUE : handle === PORT_FALSE ? PORT_FALSE : undefined;
      return [
        ...prev,
        {
          id,
          source,
          target,
          sourceHandle: handle,
          targetHandle: "in",
          label: branchPort === "true" ? "是" : branchPort === "false" ? "否" : undefined,
          className: branchPort ? `wf-edge wf-edge-${branchPort}` : "wf-edge",
          style:
            branchPort === "true"
              ? {stroke: "var(--accent)"}
              : branchPort === "false"
                ? {stroke: "var(--danger)"}
                : undefined,
        },
      ];
    });
  }, []);

  const onNodesDelete = useCallback((deleted: Node[]) => {
    setEdges((prev) =>
      prev.filter((edge) => !deleted.some((node) => node.id === edge.source || node.id === edge.target)),
    );
    setSelectedId("");
  }, []);

  const onNodeClick: NodeMouseHandler = useCallback((_event, node) => {
    setSelectedId(node.id);
  }, []);

  function addNode(kind: NodeKind) {
    const id = nextNodeId(
      kind,
      nodes.map((node) => node.id),
    );
    const bounds = wrapRef.current?.getBoundingClientRect();
    const position = bounds
      ? screenToFlowPosition({x: bounds.left + bounds.width / 2, y: bounds.top + bounds.height / 2})
      : {x: 0, y: 0};
    // 新建 agent 节点时用真实存在的 Agent 兜底：填一个编出来的名字能存进库，
    // 却要等到运行才报 agent_not_found。
    const fallbackAgent = agents[0]?.name;
    setNodes((prev) => [
      ...prev,
      {
        id,
        type: "workflow",
        position: {x: position.x - 70, y: position.y - 30},
        data: {kind, spec: defaultSpecFor(kind, fallbackAgent)},
      },
    ]);
    setSelectedId(id);
    onDirty(true);
  }

  function removeSelected() {
    if (!selectedId) return;
    setNodes((prev) => prev.filter((node) => node.id !== selectedId));
    setEdges((prev) => prev.filter((edge) => edge.source !== selectedId && edge.target !== selectedId));
    setSelectedId("");
    onDirty(true);
  }

  function updateSelectedSpec(patch: Record<string, unknown>) {
    setNodes((prev) =>
      prev.map((node) => {
        if (node.id !== selectedId) return node;
        const data = node.data as {kind: NodeKind; spec: Record<string, unknown>};
        return {...node, data: {...data, spec: {...data.spec, ...patch}}};
      }),
    );
    onDirty(true);
  }

  function changeSelectedKind(kind: NodeKind) {
    setNodes((prev) =>
      prev.map((node) => {
        if (node.id !== selectedId) return node;
        // 换 kind 时重置配置：旧 kind 的字段（prompt / when / ask…）对新 kind 无意义，
        // 留着会让后端校验报「缺少 xxx」。
        return {...node, data: {kind, spec: defaultSpecFor(kind, agents[0]?.name)}};
      }),
    );
    onDirty(true);
  }

  const specForSave = useMemo(
    () =>
      graphToSpec(
        graph,
        name,
        initialSpec.output && typeof initialSpec.output === "object"
          ? (initialSpec.output as Record<string, unknown>)
          : undefined,
      ),
    [graph, name, initialSpec.output],
  );
  const displayEdges = useMemo(
    () =>
      edges.map((edge) => ({
        ...edge,
        label:
          edge.sourceHandle === PORT_TRUE ? t("是") : edge.sourceHandle === PORT_FALSE ? t("否") : edge.label,
      })),
    [edges, t],
  );

  return (
    <div className="wf-canvas" ref={wrapRef}>
      <ReactFlow
        nodes={nodes}
        edges={displayEdges}
        nodeTypes={nodeTypes}
        onNodesChange={(changes) => setNodes((prev) => applyLocalChanges(prev, changes))}
        onEdgesChange={(changes) => setEdges((prev) => applyLocalChanges(prev, changes))}
        onConnect={onConnect}
        onNodesDelete={onNodesDelete}
        onNodeClick={onNodeClick}
        onPaneClick={() => setSelectedId("")}
        onMoveStart={() => onDirty(true)}
        fitView
        proOptions={{hideAttribution: false}}
        defaultEdgeOptions={{type: "smoothstep"}}
      >
        <Background gap={16} />
        <Controls />
        <MiniMap pannable zoomable />
        <Panel position="top-left">
          <Card size="small" className="wf-canvas-panel">
            <div className="wf-canvas-panel-inner">
              <FormItem label={name ? t("工作流名称") : ""}>
                <Input
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value);
                    onDirty(true);
                  }}
                  aria-label={t("工作流名称")}
                  placeholder={t("工作流名称")}
                />
              </FormItem>
              <div className="wf-kind-list">
                {NODE_KINDS.map((kind) => (
                  <Button key={kind} size="small" icon={<Plus size={14} />} onClick={() => addNode(kind)}>
                    {kind}
                  </Button>
                ))}
              </div>
            </div>
          </Card>
        </Panel>
        <Panel position="top-right">
          <Inline className="wf-canvas-actions">
            <Button
              size="small"
              icon={<Wand2 size={15} />}
              disabled={busy || issues.length > 0}
              onClick={() => onValidate(specForSave)}
            >
              {t("校验")}
            </Button>
            <Button
              size="small"
              type="primary"
              icon={<Save size={15} />}
              loading={busy}
              disabled={issues.length > 0}
              onClick={() => onSave(specForSave)}
            >
              {t("保存定义")}
            </Button>
          </Inline>
        </Panel>
      </ReactFlow>

      {issues.length > 0 && (
        <div className="wf-canvas-issues">
          {issues.map((issue) => (
            <Tag key={issue} color="error">
              {issue}
            </Tag>
          ))}
        </div>
      )}

      {selected && (
        <NodeInspector
          node={selected}
          agents={agents}
          onKindChange={changeSelectedKind}
          onSpecChange={updateSelectedSpec}
          onRemove={removeSelected}
        />
      )}
    </div>
  );
}

/**
 * React Flow 的变更集里只有 `position` / `remove` / `select` 三类是我们关心的。
 * 这里不引 `applyNodeChanges`（它是按类型分发的完整实现），而是自己挑需要的——
 * 好处是**不会因为库升级改了变更集形状**就把画布搞坏，而且我们只需要 position。
 *
 * 注意变更集是**可迭代对象**（`NodeChangeset`），不是数组——不能直接索引或
 * 当数组用，要先 `Array.from` 展开。
 */
type LocalChange = {
  type: string;
  id: string;
  position?: {x: number; y: number};
  dragging?: boolean;
  selected?: boolean;
};

function applyLocalChanges<T extends Node | Edge>(items: T[], changes: Iterable<LocalChange>): T[] {
  let next = items;
  for (const change of changes) {
    if (change.type === "remove") {
      next = next.filter((item) => item.id !== change.id);
      continue;
    }
    if (change.type === "position" && change.position) {
      const position = change.position;
      next = next.map((item) => (item.id === change.id ? {...item, position} : item)) as T[];
      continue;
    }
    if (change.type === "select") {
      next = next.map((item) => (item.id === change.id ? {...item, selected: change.selected} : item)) as T[];
    }
  }
  return next;
}

/** 右侧节点配置面板。 */
function NodeInspector({
  node,
  agents,
  onKindChange,
  onSpecChange,
  onRemove,
}: {
  node: Node;
  agents: {id: string; name: string}[];
  onKindChange: (kind: NodeKind) => void;
  onSpecChange: (patch: Record<string, unknown>) => void;
  onRemove: () => void;
}) {
  const {kind, spec} = node.data as {kind: NodeKind; spec: Record<string, unknown>};
  const str = (key: string) => (typeof spec[key] === "string" ? (spec[key] as string) : "");
  const {t} = usePreferences();
  // Agent 用下拉而不是自由输入：填一个不存在的 Agent 名字能过校验，
  // 却要等运行才报 agent_not_found。这里列的是当前租户真实存在的 Agent。
  const agentOptions = agents.map((item) => ({value: item.name, label: item.name}));

  return (
    <Card
      size="small"
      className="wf-inspector"
      title={t("节点 {0}", node.id)}
      extra={
        <Button
          size="small"
          type="text"
          danger
          icon={<DeleteOutlined size={15} />}
          aria-label={t("删除节点")}
          onClick={onRemove}
        />
      }
    >
      <div className="stack">
        <FormItem label={t("类型")} extra={t(KIND_HINT[kind])}>
          <Select
            value={kind}
            onChange={(next) => onKindChange(next as NodeKind)}
            options={NODE_KINDS.map((item) => ({value: item, label: t(KIND_LABEL[item])}))}
          />
        </FormItem>

        {kind === "agent" && (
          <>
            <FormItem
              label="Agent"
              extra={agentOptions.length ? undefined : t("当前租户还没有 Agent，先去创建一个。")}
            >
              {agentOptions.length ? (
                <Select
                  value={str("agent")}
                  onChange={(next) => onSpecChange({agent: next})}
                  options={agentOptions}
                  placeholder={t("选择 Agent")}
                />
              ) : (
                <Input
                  value={str("agent")}
                  onChange={(event) => onSpecChange({agent: event.target.value})}
                  aria-label="Agent"
                  placeholder={t("Agent 名称或 id")}
                />
              )}
            </FormItem>
            <FormItem label="Prompt">
              <Input.TextArea
                rows={4}
                value={str("prompt")}
                onChange={(event) => onSpecChange({prompt: event.target.value})}
                aria-label="Prompt"
                placeholder="{{input.topic}}"
              />
            </FormItem>
            <FormItem label={t("会话")}>
              <Select
                value={str("session") || "own"}
                onChange={(next) => onSpecChange({session: next})}
                options={[
                  {value: "own", label: t("own（独立会话）")},
                  {value: "shared", label: t("shared（同一次执行内共用）")},
                ]}
              />
            </FormItem>
          </>
        )}

        {kind === "tool" && (
          <FormItem label={t("工具名")}>
            <Input
              value={str("tool")}
              onChange={(event) => onSpecChange({tool: event.target.value})}
              aria-label={t("工具名")}
              placeholder="current_time"
            />
          </FormItem>
        )}

        {kind === "branch" && (
          <FormItem label={t("条件（when）")}>
            <Input.TextArea
              rows={3}
              value={str("when")}
              onChange={(event) => onSpecChange({when: event.target.value})}
              aria-label={t("条件")}
              placeholder="{{draft.count}} > 0"
            />
          </FormItem>
        )}

        {kind === "loop" && (
          <>
            <FormItem label={t("迭代对象（over）")}>
              <Input
                value={str("over")}
                onChange={(event) => onSpecChange({over: event.target.value})}
                aria-label={t("迭代对象")}
                placeholder="{{input.items}}"
              />
            </FormItem>
            <FormItem label={t("次数（times）")}>
              <Input
                value={typeof spec.times === "number" ? String(spec.times) : ""}
                onChange={(event) =>
                  onSpecChange({times: event.target.value === "" ? undefined : Number(event.target.value)})
                }
                aria-label={t("次数")}
              />
            </FormItem>
            <FormItem label={t("循环体（step）")} extra={t("只支持 agent / tool / noop，不能嵌套循环。")}>
              <Input.TextArea
                rows={3}
                value={typeof spec.step === "object" && spec.step ? JSON.stringify(spec.step, null, 2) : ""}
                onChange={(event) => {
                  try {
                    onSpecChange({step: JSON.parse(event.target.value)});
                  } catch {
                    /* 输入中途的非法 JSON 不落盘，等用户写完再校验 */
                  }
                }}
                aria-label={t("循环体")}
                placeholder={t('{"kind":"agent","agent":"writer","prompt":"处理 {{item}}"}')}
              />
            </FormItem>
          </>
        )}

        {kind === "approval" && (
          <FormItem label={t("审批提示（ask）")}>
            <Input.TextArea
              rows={2}
              value={str("ask")}
              onChange={(event) => onSpecChange({ask: event.target.value})}
              aria-label={t("审批提示")}
            />
          </FormItem>
        )}

        {kind === "script" && (
          <>
            <FormItem label={t("代码（Python）")}>
              <Input.TextArea
                rows={6}
                value={str("code")}
                onChange={(event) => onSpecChange({code: event.target.value})}
                aria-label={t("代码")}
                placeholder="print(1)"
              />
            </FormItem>
            <FormItem label={t("超时（秒）")}>
              <Input
                value={typeof spec.timeout_seconds === "number" ? String(spec.timeout_seconds) : "10"}
                onChange={(event) => onSpecChange({timeout_seconds: Number(event.target.value) || 10})}
                aria-label={t("超时")}
              />
            </FormItem>
          </>
        )}

        {kind === "http" && (
          <>
            <FormItem label={t("方法")}>
              <Select
                value={str("method") || "GET"}
                onChange={(next) => onSpecChange({method: String(next)})}
                options={["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"].map((method) => ({
                  value: method,
                  label: method,
                }))}
              />
            </FormItem>
            <FormItem label="URL">
              <Input
                value={str("url")}
                onChange={(event) => onSpecChange({url: event.target.value})}
                aria-label="URL"
                placeholder="https://example.com/api"
              />
            </FormItem>
            <FormItem label={t("超时（秒）")}>
              <Input
                value={typeof spec.timeout_seconds === "number" ? String(spec.timeout_seconds) : "10"}
                onChange={(event) => onSpecChange({timeout_seconds: Number(event.target.value) || 10})}
                aria-label={t("HTTP 超时")}
              />
            </FormItem>
            <Alert
              type="info"
              showIcon
              message={t(
                "headers / body / max_response_bytes 用 JSON 编辑器写；默认拒绝私网地址且不跟随跳转。",
              )}
            />
          </>
        )}

        {kind === "form" && (
          <>
            <FormItem label={t("表单说明（ask）")}>
              <Input.TextArea
                rows={2}
                value={str("ask")}
                onChange={(event) => onSpecChange({ask: event.target.value})}
                aria-label={t("表单说明")}
              />
            </FormItem>
            <Alert
              type="info"
              showIcon
              message={t(
                "fields 用 JSON 编辑器写：name / label / type(text|textarea|number|boolean|select) / required / options。",
              )}
            />
          </>
        )}

        {kind === "delay" && (
          <FormItem label={t("等待秒数")}>
            <Input
              value={typeof spec.seconds === "number" ? String(spec.seconds) : "60"}
              onChange={(event) => onSpecChange({seconds: Number(event.target.value) || 0})}
              aria-label={t("等待秒数")}
              placeholder="60"
            />
          </FormItem>
        )}

        {kind === "subflow" && (
          <>
            <FormItem label={t("子工作流")}>
              <Input
                value={str("workflow")}
                onChange={(event) => onSpecChange({workflow: event.target.value})}
                aria-label={t("子工作流")}
                placeholder={t("工作流名称或 id")}
              />
            </FormItem>
            <Alert type="info" showIcon message={t("input 用 JSON 编辑器写；嵌套深度与环路由服务端限制。")} />
          </>
        )}

        {kind === "noop" && (
          <Alert type="info" showIcon message={t("空操作节点：什么都不做，通常用作汇聚点。")} />
        )}
      </div>
    </Card>
  );
}

/**
 * 对外组件。`spec` 变化时重置画布，`onSave` 拿到的是糖形态的 spec。
 */
export default function WorkflowCanvas({
  spec,
  agents,
  busy,
  onSave,
  onValidate,
  onError,
}: {
  spec: Record<string, unknown>;
  agents: {id: string; name: string}[];
  busy: boolean;
  onSave: (spec: Record<string, unknown>) => void;
  onValidate: (spec: Record<string, unknown>) => void;
  onError: (err: unknown) => void;
}) {
  // 画布内部用 onDirty 标记改动；外层目前不消费这个状态，因此只取 setter。
  const [, setDirty] = useState(false);
  const key = useMemo(() => JSON.stringify(spec), [spec]);

  return (
    <div className="wf-canvas-wrap">
      <ReactFlowProvider>
        <CanvasInner
          key={key}
          initialSpec={spec}
          agents={agents}
          busy={busy}
          onDirty={setDirty}
          onSave={onSave}
          onValidate={(next) => {
            try {
              onValidate(next);
            } catch (err) {
              onError(err);
            }
          }}
        />
      </ReactFlowProvider>
    </div>
  );
}
