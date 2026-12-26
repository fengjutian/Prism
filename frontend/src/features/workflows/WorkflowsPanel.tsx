import type {TagColor} from "@prism/ui";
import {useCallback, useEffect, useMemo, useState} from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Empty,
  FormItem,
  Input,
  Modal,
  Popconfirm,
  Select,
  Inline,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Text,
} from "@prism/ui";
import {Workflow, FilePlus, History, Workflow as WorkflowIcon} from "lucide-react";
import type {TableColumnsType} from "@prism/ui";
import {Trash2 as DeleteOutlined, Play, RefreshCw as ReloadOutlined, Check, Save} from "lucide-react";
import {api} from "../../api";
import type {WorkflowTemplate} from "../../client/workflows";
import type {Agent, WorkflowDefinition, WorkflowExecutionDetail, WorkflowFormField} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {lazy, Suspense} from "react";
import "./workflowActions.css";
import {WorkflowDiagram} from "./WorkflowDiagram";

const WorkflowJsonEditor = lazy(() => import("./WorkflowJsonEditor"));
const WorkflowCanvas = lazy(() => import("./WorkflowCanvas"));

/**
 * 工作流（编排）视图。
 *
 * **两条编辑路径，一份数据。** 「画布」页签拖拽编排，「新建工作流」页签写 JSON，
 * 两者改的都是同一个 `spec`：画布存的是「糖」形态（next / then / else），
 * 后端 `dsl.load()` 会展开成边表再执行。切换页签不会丢改动——
 * 画布保存后 JSON 编辑器里就是同一份定义。
 *
 * 拖拽画布的取舍见 docs/features/workflows/workflow-dsl.md §7。
 */
function sampleSpec(agentName: string): string {
  return JSON.stringify(
    {
      name: "审批后发布",
      nodes: [
        {
          id: "draft",
          kind: "agent",
          agent: agentName,
          prompt: "为 {{input.topic}} 写一段不超过 100 字的摘要",
          position: {x: 0, y: 120},
        },
        {id: "confirm", kind: "approval", ask: "确认发布：{{draft.text}}", position: {x: 320, y: 120}},
        {id: "publish", kind: "noop", input: {published: true}, position: {x: 640, y: 120}},
      ],
      edges: [
        {from: "draft", to: "confirm"},
        {from: "confirm", to: "publish"},
      ],
      output: {body: "{{draft.text}}"},
    },
    null,
    2,
  );
}

/**
 * 这份定义是否引用了某个 Agent。
 *
 * 不只看顶层 `nodes[].agent`：loop 的 `step` 与子流程同样可能带 `agent` 字段，
 * 所以按「任意层级的 agent 键」递归判断。名字和 id 都接受——DSL 两种写法都合法。
 */
export function workflowMentionsAgent(
  spec: Record<string, unknown>,
  names: Set<string>,
  seen: WeakSet<object> = new WeakSet(),
): boolean {
  const visit = (value: unknown): boolean => {
    if (Array.isArray(value)) return value.some((item) => visit(item));
    if (!value || typeof value !== "object") return false;
    if (seen.has(value as object)) return false;
    seen.add(value as object);
    return Object.entries(value as Record<string, unknown>).some(([key, child]) => {
      if (key === "agent" && typeof child === "string" && names.has(child)) return true;
      return visit(child);
    });
  };
  return visit(spec);
}

function statusColor(status: string): TagColor {
  if (status === "succeeded") return "success";
  if (status === "failed") return "error";
  if (
    status === "waiting_approval" ||
    status === "waiting_form" ||
    status === "waiting_delay" ||
    status === "waiting_subflow"
  )
    return "warning";
  if (status === "running") return "processing";
  return "default";
}

export function WorkflowsPanel({
  agents,
  onError,
  agentFilter = null,
  embedded = false,
}: {
  agents: Agent[];
  onError: (err: unknown) => void;
  /** 嵌入 Agent Studio 时只显示引用了这个 Agent 的定义，并用它预填新工作流。 */
  agentFilter?: Agent | null;
  /** 去掉页面级内边距，交给宿主容器控制高度。 */
  embedded?: boolean;
}) {
  const {t, language} = usePreferences();
  const {message} = App.useApp();
  const [definitions, setDefinitions] = useState<WorkflowDefinition[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [activeTab, setActiveTab] = useState("definitions");
  // 画布第一次打开时才挂载（隐藏容器里测不到尺寸，fitView 会把节点叠到 0,0）；
  // 之后保持挂载，切页签不丢未保存的拖动。
  const [canvasOpened, setCanvasOpened] = useState(false);
  const [executions, setExecutions] = useState<WorkflowExecutionDetail[]>([]);
  const [detail, setDetail] = useState<WorkflowExecutionDetail | null>(null);
  const [formValues, setFormValues] = useState<Record<string, unknown>>({});
  const [mermaid, setMermaid] = useState("");
  const [showDiagram, setShowDiagram] = useState(false);
  const [runDraft, setRunDraft] = useState<string | null>(null);
  const [invalidInput, setInvalidInput] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const [name, setName] = useState(t("审批后发布"));
  // JSON 编辑器与画布共用同一份初始定义：切页签时两边看到的是同一件事。
  const [initialSpecText] = useState(() => sampleSpec(agentFilter?.name ?? agents[0]?.name ?? "writer"));
  const [specText, setSpecText] = useState(initialSpecText);
  const [canvasSpec, setCanvasSpec] = useState<Record<string, unknown>>(
    () => JSON.parse(initialSpecText) as Record<string, unknown>,
  );
  const [canvasName, setCanvasName] = useState(t("审批后发布"));
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [choosing, setChoosing] = useState(false);
  const [templateId, setTemplateId] = useState("");
  const [boundAgent, setBoundAgent] = useState("");
  const pickedTemplate = templates.find((row) => row.id === templateId);
  const templateLabels: Record<string, [string, string]> = {
    "site-regression": [t("网站复刻验收"), t("比较三种视口，未通过时生成差异报告。")],
    "site-batch": [t("多页面响应式巡检"), t("逐页检查溢出及资源加载，最多十页。")],
    "workflow-review": [t("工作流运行前检查"), t("检查步骤顺序、工具需求与运行风险。")],
    "api-regression": [t("本地 API 回归测试"), t("校验响应示例后运行本地接口用例。")],
    "market-research": [t("市场调研流水线"), t("并行调研、汇总、审批与成文。")],
  };
  useEffect(() => {
    let active = true;
    if (api.workflowTemplates)
      void api
        .workflowTemplates()
        .then(({items}) => {
          if (active) setTemplates(items);
        })
        .catch(onError);
    return () => {
      active = false;
    };
  }, [onError]);

  function applyTemplate() {
    if (!pickedTemplate) return;
    const agent = agentFilter?.id || boundAgent;
    const title = templateLabels[pickedTemplate.id]?.[0] ?? pickedTemplate.name;
    const spec = JSON.parse(
      JSON.stringify(pickedTemplate.spec, (key, value) =>
        agent && key === "agent" && value === "{{input.agent}}" ? agent : value,
      ),
    );
    spec.name = title;
    setName(title);
    setSpecText(JSON.stringify(spec, null, 2));
    setChoosing(false);
  }

  function exampleFor(spec?: Record<string, unknown>, bound = false) {
    const signature = (value?: Record<string, unknown>) =>
      Array.isArray(value?.nodes) && value.nodes.length
        ? JSON.stringify(value.nodes.map((node) => [node?.id, node?.kind, node?.tool, node?.step?.tool]))
        : undefined;
    const key = signature(spec);
    const template = templates.find((row) => key && signature(row.spec) === key);
    if (!template?.sample_input) return "{}";
    const draft = {...template.sample_input};
    if (bound || !JSON.stringify(spec).includes("{{input.agent}}")) delete draft.agent;
    return JSON.stringify(draft, null, 2);
  }

  const current = useMemo(
    () => definitions.find((item) => item.id === selected) ?? null,
    [definitions, selected],
  );

  const filterId = agentFilter?.id;
  const filterName = agentFilter?.name;

  const reload = useCallback(async () => {
    try {
      const page = await api.workflowDefinitions();
      const names = filterId && filterName ? new Set([filterId, filterName]) : null;
      const items = names ? page.items.filter((item) => workflowMentionsAgent(item.spec, names)) : page.items;
      setDefinitions(items);
      setSelected((prev) => prev || items[0]?.id || "");
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
    // 只用 id/name 做依赖：Agent 对象每次刷新会是新引用，不该因此重查。
  }, [onError, filterId, filterName]);

  useEffect(() => {
    void reload();
  }, [reload]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: 只在表单节点变化时重置，避免刷新覆盖已填内容
  useEffect(() => {
    if (!detail?.form) return;
    const initial: Record<string, unknown> = {};
    for (const field of detail.form.fields) {
      if (field.type === "boolean") initial[field.name] = false;
    }
    setFormValues(initial);
  }, [detail?.id, detail?.form?.node_id]);

  useEffect(() => {
    setMermaid("");
    setExecutions([]);
    if (!current) return;
    let stale = false;
    api
      .workflowDiagram(current.id)
      .then((body) => {
        if (!stale) setMermaid(body.mermaid);
      })
      .catch((err) => {
        if (!stale) onError(err);
      });
    api
      .workflowExecutions(current.id)
      .then((page) => {
        if (!stale) setExecutions(page.items);
      })
      .catch((err) => {
        if (!stale) onError(err);
      });
    return () => {
      stale = true;
    };
  }, [current, onError]);

  async function validate() {
    try {
      const result = await api.validateWorkflowSpec(JSON.parse(specText) as Record<string, unknown>);
      message.success(t("校验通过：{0} 个节点、{1} 条边", result.node_count, result.edge_count));
    } catch (err) {
      onError(err);
    }
  }

  /** 校验画布里的定义。走的是同一个后端校验接口，规则完全一致。 */
  async function validateCanvas(spec: Record<string, unknown>) {
    try {
      const result = await api.validateWorkflowSpec(spec);
      message.success(t("校验通过：{0} 个节点、{1} 条边", result.node_count, result.edge_count));
    } catch (err) {
      onError(err);
    }
  }

  /** 保存画布里的定义：已存在就改，新建就建。 */
  async function saveCanvas(spec: Record<string, unknown>) {
    setBusy(true);
    try {
      if (current) {
        await api.updateWorkflowDefinition(current.id, {name: canvasName.trim() || current.name, spec});
        message.success(t("已保存定义，版本 {0}", (current.version ?? 1) + 1));
      } else {
        const created = await api.createWorkflowDefinition({name: canvasName.trim() || "workflow", spec});
        message.success(t("已保存定义，版本 {0}", created.version));
        await reload();
        setSelected(created.id);
      }
      // 画布保存后把 JSON 编辑器也同步成同一份——两条路径看到的是同一件事。
      setSpecText(JSON.stringify(spec, null, 2));
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  /** 从 JSON 编辑器切到画布：把当前 JSON 解析成画布能吃的 spec。 */
  function openCanvasFromJson() {
    try {
      const parsed = JSON.parse(specText) as Record<string, unknown>;
      setCanvasSpec(parsed);
      setCanvasName(String(parsed.name ?? name));
      setActiveTab("canvas");
      setCanvasOpened(true);
    } catch (err) {
      onError(err);
    }
  }

  /** 从画布切回 JSON：把画布的 spec 序列化回文本。 */
  function openJsonFromCanvas() {
    setSpecText(JSON.stringify(canvasSpec, null, 2));
    setActiveTab("create");
  }

  async function create() {
    setBusy(true);
    try {
      const spec = JSON.parse(specText) as Record<string, unknown>;
      const created = await api.createWorkflowDefinition({name: name.trim() || "workflow", spec});
      setName(t("审批后发布"));
      await reload();
      setSelected(created.id);
      message.success(t("已保存定义，版本 {0}", created.version));
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function remove(item: WorkflowDefinition) {
    setBusy(true);
    try {
      await api.deleteWorkflowDefinition(item.id);
      if (selected === item.id) setSelected("");
      await reload();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function run(item: WorkflowDefinition, input: string) {
    if (busy || !item.enabled) return;
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(input.trim() || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new TypeError();
    } catch {
      setInvalidInput(true);
      return;
    }
    setBusy(true);
    try {
      const started = await api.runWorkflow(item.id, parsed);
      setRunDraft(null);
      setDetail(await api.workflowExecution(started.id));
      setExecutions((await api.workflowExecutions(item.id)).items);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function refreshDetail(id: string) {
    try {
      setDetail(await api.workflowExecution(id));
    } catch (err) {
      onError(err);
    }
  }

  async function decide(approved: boolean, token?: string) {
    if (!detail) return;
    setBusy(true);
    try {
      setDetail(
        await api.approveWorkflowExecution(detail.id, {
          approved,
          reason: t("界面审批"),
          token,
        }),
      );
      if (current) setExecutions((await api.workflowExecutions(current.id)).items);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function resume(id: string) {
    setBusy(true);
    try {
      setDetail(await api.resumeWorkflowExecution(id));
      if (current) setExecutions((await api.workflowExecutions(current.id)).items);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function replayNode(nodeId: string) {
    if (!detail) return;
    setBusy(true);
    try {
      setDetail(await api.replayWorkflowNode(detail.id, nodeId));
      if (current) setExecutions((await api.workflowExecutions(current.id)).items);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function submitForm(
    form: {token?: string; fields?: WorkflowFormField[]} | null | undefined = detail?.form,
  ) {
    if (!detail || !form) return;
    const names = new Set((form.fields ?? []).map((field) => field.name));
    const values = Object.fromEntries(
      Object.entries(formValues).filter(([name]) => names.size === 0 || names.has(name)),
    );
    setBusy(true);
    try {
      setDetail(
        await api.submitWorkflowForm(detail.id, {
          values,
          token: form.token,
        }),
      );
      setFormValues({});
      if (current) setExecutions((await api.workflowExecutions(current.id)).items);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  const definitionColumns: TableColumnsType<WorkflowDefinition> = [
    {title: t("名称"), dataIndex: "name", key: "name", ellipsis: true},
    {
      title: t("版本"),
      dataIndex: "version",
      key: "version",
      width: 64,
      render: (value: number) => <span className="muted small">v{value}</span>,
    },
    {
      title: t("更新时间"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 150,
      render: (value: string) => <span className="muted small">{time(value, language)}</span>,
    },
    {
      title: "",
      key: "actions",
      width: 96,
      align: "right",
      render: (_, item) => (
        <Inline size={4} style={{flexWrap: "nowrap", justifyContent: "flex-end"}}>
          <Tooltip title={t("运行")}>
            <Button
              size="small"
              type="text"
              className="workflow-row-action workflow-run"
              aria-haspopup="dialog"
              icon={<Play size={15} strokeWidth={1.6} fill="currentColor" aria-hidden="true" />}
              aria-label={t("运行")}
              disabled={busy || !item.enabled}
              onClick={(event) => {
                event.stopPropagation();
                setSelected(item.id);
                setInvalidInput(false);
                setRunDraft(exampleFor(item.spec));
              }}
            />
          </Tooltip>
          <Popconfirm title={t("删除这个定义？")} onConfirm={() => void remove(item)}>
            <Button
              size="small"
              type="text"
              className="workflow-row-action workflow-delete"
              icon={<DeleteOutlined size={16} strokeWidth={1.75} aria-hidden="true" />}
              aria-label={t("删除")}
              disabled={busy}
            />
          </Popconfirm>
        </Inline>
      ),
    },
  ];

  const statusLabels = new Map([
    ["succeeded", t("成功")],
    ["failed", t("失败")],
    ["running", t("执行中")],
    ["cancelled", t("已取消")],
    ["waiting_approval", t("等待审批")],
    ["waiting_form", t("等待填写表单")],
    ["waiting_delay", t("等待定时恢复")],
    ["waiting_subflow", t("等待子流程完成")],
  ]);
  const executionColumns: TableColumnsType<WorkflowExecutionDetail> = [
    {
      title: t("状态"),
      dataIndex: "status",
      key: "status",
      width: 140,
      render: (value: string) => <Tag color={statusColor(value)}>{statusLabels.get(value) ?? value}</Tag>,
    },
    {
      title: t("已完成步数"),
      dataIndex: "step",
      key: "step",
      width: 120,
    },
    {
      title: t("当前节点"),
      dataIndex: "current_node",
      key: "current_node",
      render: (value) => (value ? <code>{String(value)}</code> : "—"),
    },
    {
      title: t("开始时间"),
      dataIndex: "created_at",
      key: "created_at",
      width: 150,
      render: (value: string) => <span className="muted small">{time(value, language)}</span>,
    },
    {
      title: t("操作"),
      key: "actions",
      width: 92,
      align: "right",
      render: (_, item) => (
        <Button
          size="small"
          type="link"
          onClick={(event) => {
            event.stopPropagation();
            void refreshDetail(item.id);
          }}
        >
          {item.status === "waiting_approval" ? t("审批") : t("详情")}
        </Button>
      ),
    },
  ];

  return (
    <div className={embedded ? "workflow-embedded" : "workspace-page"}>
      {embedded && (
        <div className="workflow-embedded-note" role="status">
          <Workflow size={14} aria-hidden="true" />
          {t(
            "只显示引用了 {0} 的工作流；新建时也会用这个 Agent 预填。",
            agentFilter?.name ?? t("当前 Agent"),
          )}
        </div>
      )}
      <Tabs
        className="workspace-tabs"
        lazy
        activeKey={activeTab}
        onChange={(key) => {
          setActiveTab(key);
          if (key === "canvas") setCanvasOpened(true);
        }}
        tabBarExtraContent={
          activeTab === "definitions" ? (
            <Button
              size="small"
              type="text"
              icon={<ReloadOutlined />}
              aria-label={t("刷新")}
              onClick={() => void reload()}
            />
          ) : undefined
        }
        items={[
          {
            key: "definitions",
            icon: <Workflow className="workspace-tab-icon" aria-hidden="true" />,
            label: t("工作流定义"),
            children: (
              <div className="workspace-tabs-pane">
                <Table<WorkflowDefinition>
                  rowKey="id"
                  size="small"
                  columns={definitionColumns}
                  dataSource={definitions}
                  loading={loading}
                  pagination={false}
                  scroll={{x: 480}}
                  rowClassName={(item) => (item.id === selected ? "row-selected" : "")}
                  onRow={(item) => ({onClick: () => setSelected(item.id)})}
                  locale={{
                    emptyText: (
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        description={
                          agentFilter
                            ? t("这个 Agent 还没有参与任何工作流。切到「新建工作流」创建一条。")
                            : t("还没有工作流定义。")
                        }
                      />
                    ),
                  }}
                />
              </div>
            ),
          },
          {
            key: "canvas",
            icon: <WorkflowIcon className="workspace-tab-icon" aria-hidden="true" />,
            label: t("画布"),
            children: (
              <div className="workspace-tabs-pane workflow-canvas-pane">
                {canvasOpened && (
                  <Card size="small">
                    <div className="stack">
                      <Inline wrap>
                        <Select
                          aria-label={t("工作流定义")}
                          placeholder={t("选一个已有定义来编辑")}
                          value={current?.id ?? ""}
                          onChange={(next) => {
                            setSelected(next);
                            const picked = definitions.find((item) => item.id === next);
                            if (picked) {
                              setCanvasSpec(picked.spec);
                              setCanvasName(picked.name);
                            }
                          }}
                          options={definitions.map((item) => ({value: item.id, label: item.name}))}
                        />
                        <Button size="small" onClick={openCanvasFromJson}>
                          {t("从 JSON 编辑器载入")}
                        </Button>
                        <Button size="small" onClick={openJsonFromCanvas}>
                          {t("导出成 JSON")}
                        </Button>
                      </Inline>
                      <Suspense fallback={<div className="muted small">{t("加载画布…")}</div>}>
                        <WorkflowCanvas
                          spec={canvasSpec}
                          agents={agents}
                          busy={busy}
                          onError={onError}
                          onSave={(spec) => void saveCanvas(spec)}
                          onValidate={(spec) => void validateCanvas(spec)}
                        />
                      </Suspense>
                    </div>
                  </Card>
                )}
              </div>
            ),
          },

          {
            key: "create",
            icon: <FilePlus className="workspace-tab-icon" aria-hidden="true" />,
            label: t("新建工作流"),
            children: (
              <Card size="small">
                <div className="stack">
                  <Inline wrap>
                    <Button
                      disabled={!templates.length || busy}
                      onClick={() => {
                        setTemplateId(
                          templates.find((row) => row.id === "site-regression")?.id ?? templates[0]?.id ?? "",
                        );
                        setBoundAgent(agentFilter?.id ?? agents[0]?.id ?? "");
                        setChoosing(true);
                      }}
                    >
                      {t("套用工作流模板")}
                    </Button>
                  </Inline>
                  <FormItem label={t("名称")}>
                    <Input
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                      placeholder={t("例如：周报生成")}
                    />
                  </FormItem>
                  <FormItem
                    label={t("定义（JSON）")}
                    extra={t(
                      "节点：agent / tool / branch / loop / approval / noop / script（沙箱，默认需审批）。并行=一个节点出两条边，汇聚=两条边进一个节点。",
                    )}
                  >
                    <Suspense
                      fallback={
                        <Input.TextArea
                          rows={18}
                          value={specText}
                          onChange={(event) => setSpecText(event.target.value)}
                          spellCheck={false}
                          className="mono"
                        />
                      }
                    >
                      <WorkflowJsonEditor value={specText} onChange={setSpecText} />
                    </Suspense>
                  </FormItem>
                </div>
                <Inline>
                  <Button icon={<Check size={18} strokeWidth={1.75} />} onClick={() => void validate()}>
                    {t("只校验")}
                  </Button>
                  <Button
                    type="primary"
                    icon={<Save size={18} strokeWidth={1.75} />}
                    loading={busy}
                    onClick={() => void create()}
                  >
                    {t("保存定义")}
                  </Button>
                  <Button icon={<WorkflowIcon size={18} strokeWidth={1.75} />} onClick={openCanvasFromJson}>
                    {t("在画布里编辑")}
                  </Button>
                </Inline>
              </Card>
            ),
          },

          {
            key: "execution",
            icon: <History className="workspace-tab-icon" aria-hidden="true" />,
            label: t("执行记录"),
            children: (
              <Card size="small">
                <div className="workflow-history">
                  <div className="workflow-history-toolbar">
                    <Select
                      aria-label={t("工作流定义")}
                      placeholder={t("工作流定义")}
                      value={current?.id}
                      onChange={setSelected}
                      options={definitions.map((item) => ({
                        value: item.id,
                        label: `${item.name} · v${item.version}`,
                      }))}
                    />
                    {mermaid && (
                      <Button
                        icon={<Workflow size={15} aria-hidden="true" />}
                        onClick={() => setShowDiagram(true)}
                      >
                        {t("流程图")}
                      </Button>
                    )}
                  </div>
                  <Table<WorkflowExecutionDetail>
                    className="workflow-history-table"
                    rowKey="id"
                    size="small"
                    columns={executionColumns}
                    dataSource={executions}
                    pagination={false}
                    scroll={{x: 700}}
                    onRow={(item) => ({
                      onClick: () => void refreshDetail(item.id),
                      style: {cursor: "pointer"},
                    })}
                    locale={{
                      emptyText: (
                        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有执行记录。")} />
                      ),
                    }}
                  />
                </div>
              </Card>
            ),
          },
        ]}
      />

      <Modal
        open={showDiagram}
        title={t("流程图")}
        width="min(880px, 94vw)"
        footer={null}
        onCancel={() => setShowDiagram(false)}
      >
        {showDiagram && <WorkflowDiagram key={mermaid} source={mermaid} />}
      </Modal>
      <Modal
        open={choosing}
        title={t("选择内置模板")}
        okText={t("使用此模板")}
        onCancel={() => setChoosing(false)}
        onOk={applyTemplate}
      >
        <div className="stack">
          <Select
            aria-label={t("选择内置模板")}
            value={templateId}
            onChange={setTemplateId}
            options={templates.map((row) => ({
              value: row.id,
              label: templateLabels[row.id]?.[0] ?? row.name,
            }))}
          />
          {pickedTemplate && (
            <>
              <Text>{templateLabels[templateId]?.[1] ?? pickedTemplate.description}</Text>
              {pickedTemplate.parameters.includes("agent") && (
                <FormItem label={t("执行 Agent")}>
                  <Select
                    aria-label={t("执行 Agent")}
                    disabled={!!agentFilter}
                    value={boundAgent}
                    onChange={setBoundAgent}
                    options={(agentFilter ? [agentFilter] : agents).map((row) => ({
                      value: row.id,
                      label: row.name,
                    }))}
                  />
                </FormItem>
              )}
              <strong>{t("模板输入示例")}</strong>
              <pre className="mono">
                {exampleFor(pickedTemplate.spec, Boolean(agentFilter?.id || boundAgent))}
              </pre>
            </>
          )}
          <small className="muted">{t("将替换当前 JSON 草稿，不会自动保存或运行。")}</small>
        </div>
      </Modal>
      <Modal
        open={runDraft !== null && !!current}
        title={t("执行「{0}」", current?.name ?? "")}
        width="min(560px, 94vw)"
        okText={t("运行一次")}
        confirmLoading={busy}
        closeDisabled={busy}
        onCancel={() => !busy && setRunDraft(null)}
        onOk={() => {
          if (current && runDraft !== null) void run(current, runDraft);
        }}
      >
        <div className="stack">
          <strong>{t("输入参数")} · JSON</strong>
          <Input.TextArea
            aria-label={t("输入参数")}
            aria-invalid={invalidInput}
            rows={6}
            disabled={busy}
            value={runDraft ?? ""}
            onChange={(event) => {
              setRunDraft(event.target.value);
              setInvalidInput(false);
            }}
            style={{fontFamily: "ui-monospace, monospace", fontSize: 13}}
          />
          {invalidInput && <span role="alert">{t("请输入有效的 JSON 对象。")}</span>}
          <small className="muted">{t("输入就是 DSL 里的 {{input.*}}")}</small>
        </div>
      </Modal>
      <Modal
        open={Boolean(detail)}
        width={760}
        footer={null}
        title={t("执行详情")}
        onCancel={() => setDetail(null)}
      >
        {detail && (
          <div className="stack">
            <Descriptions
              size="small"
              column={3}
              items={[
                {
                  key: "status",
                  label: t("状态"),
                  children: (
                    <Tag color={statusColor(detail.status)}>
                      {statusLabels.get(detail.status) ?? detail.status}
                    </Tag>
                  ),
                },
                {key: "step", label: t("已完成步数"), children: detail.step},
                {key: "node", label: t("当前节点"), children: detail.current_node ?? "—"},
              ]}
            />
            {detail.node_state && Object.keys(detail.node_state).length > 0 ? (
              <Card size="small" title={t("并行分支状态")}>
                <Table
                  rowKey="node_id"
                  size="small"
                  pagination={false}
                  dataSource={Object.entries(detail.node_state).map(([node_id, state]) => ({
                    node_id,
                    ...state,
                    ...detail.node_policies?.[node_id],
                  }))}
                  columns={[
                    {key: "node", title: t("节点"), dataIndex: "node_id"},
                    {
                      key: "status",
                      title: t("状态"),
                      dataIndex: "status",
                      render: (value) => <Tag color={statusColor(String(value))}>{String(value)}</Tag>,
                    },
                    {key: "kind", title: t("类型"), dataIndex: "kind", render: (value) => value ?? "—"},
                    {key: "join", title: "Join", dataIndex: "join", render: (value) => value ?? "all"},
                    {
                      key: "policy",
                      title: t("失败策略"),
                      dataIndex: "on_error",
                      render: (value) => value ?? "fail_fast",
                    },
                    {
                      key: "cancellation",
                      title: t("取消策略"),
                      render: (_value, row) => {
                        const policy = row as Record<string, unknown>;
                        return policy.cancellable ? (
                          <Tag color="green">{t("可取消")}</Tag>
                        ) : (
                          <Tooltip title={String(policy.side_effect_risk ?? t("外部副作用可能继续执行"))}>
                            <Tag color="orange">{t("不可取消")}</Tag>
                          </Tooltip>
                        );
                      },
                    },
                    {
                      key: "owner",
                      title: t("执行租约"),
                      dataIndex: "claim_owner",
                      render: (value, row) =>
                        value ? (
                          <Tooltip title={String(value)}>
                            {String((row as Record<string, unknown>).claim_expires_at ?? "active")}
                          </Tooltip>
                        ) : (
                          "—"
                        ),
                    },
                    {
                      key: "actions",
                      title: "",
                      render: (_value, row) =>
                        ["failed", "cancel_failed", "cancelled"].includes(
                          String((row as Record<string, unknown>).status),
                        ) ? (
                          <Button
                            size="small"
                            disabled={busy}
                            onClick={() => void replayNode(String(row.node_id))}
                          >
                            {t("重放")}
                          </Button>
                        ) : null,
                    },
                  ]}
                />
              </Card>
            ) : null}
            {detail.error_code && (
              <Alert type="error" showIcon message={detail.error_code} description={detail.error_message} />
            )}
            {detail.approval && (
              <Alert
                type="warning"
                showIcon
                message={t("等待人工审批")}
                description={detail.approval.ask}
                action={
                  <Inline>
                    <Button size="small" type="primary" disabled={busy} onClick={() => void decide(true)}>
                      {t("批准")}
                    </Button>
                    <Button size="small" danger disabled={busy} onClick={() => void decide(false)}>
                      {t("拒绝")}
                    </Button>
                  </Inline>
                }
              />
            )}
            {(detail.interactions ?? [])
              .filter((interaction) => interaction.kind === "approval")
              .map((interaction) => (
                <Alert
                  key={interaction.node_id}
                  type="warning"
                  showIcon
                  message={t("等待并行审批：{0}", interaction.node_id)}
                  description={interaction.ask}
                  action={
                    <Inline>
                      <Button
                        size="small"
                        type="primary"
                        disabled={busy}
                        onClick={() => void decide(true, interaction.token)}
                      >
                        {t("批准")}
                      </Button>
                      <Button
                        size="small"
                        danger
                        disabled={busy}
                        onClick={() => void decide(false, interaction.token)}
                      >
                        {t("拒绝")}
                      </Button>
                    </Inline>
                  }
                />
              ))}
            {detail.form && (
              <Card size="small" title={t("等待填写表单")}>
                <div className="ui-dialog-form">
                  <Text as="p">{detail.form.ask}</Text>
                  {detail.form.fields.map((field) => (
                    <FormItem
                      key={field.name}
                      label={
                        <>
                          {field.label || field.name}
                          {field.required ? " *" : ""}
                        </>
                      }
                    >
                      {field.type === "boolean" ? (
                        <Switch
                          checked={Boolean(formValues[field.name])}
                          onChange={(checked) =>
                            setFormValues((current) => ({...current, [field.name]: checked}))
                          }
                        />
                      ) : field.type === "textarea" ? (
                        <Input.TextArea
                          rows={3}
                          value={String(formValues[field.name] ?? "")}
                          onChange={(event) =>
                            setFormValues((current) => ({...current, [field.name]: event.target.value}))
                          }
                        />
                      ) : field.type === "select" ? (
                        <Select
                          value={String(formValues[field.name] ?? "")}
                          onChange={(value) =>
                            setFormValues((current) => ({...current, [field.name]: value}))
                          }
                          options={(field.options ?? []).map((option) => ({value: option, label: option}))}
                        />
                      ) : (
                        <Input
                          type={field.type === "number" ? "number" : "text"}
                          value={String(formValues[field.name] ?? "")}
                          onChange={(event) =>
                            setFormValues((current) => ({...current, [field.name]: event.target.value}))
                          }
                        />
                      )}
                    </FormItem>
                  ))}
                  <Button type="primary" loading={busy} onClick={() => void submitForm()}>
                    {t("提交并继续")}
                  </Button>
                </div>
              </Card>
            )}
            {(detail.interactions ?? [])
              .filter((interaction) => interaction.kind === "form")
              .map((interaction) => (
                <Card
                  key={interaction.node_id}
                  size="small"
                  title={t("等待并行表单：{0}", interaction.node_id)}
                >
                  <div className="ui-dialog-form">
                    <Text as="p">{interaction.ask}</Text>
                    {(interaction.fields ?? []).map((field) => (
                      <FormItem key={field.name} label={field.label || field.name}>
                        {field.type === "boolean" ? (
                          <Switch
                            checked={Boolean(formValues[field.name])}
                            onChange={(checked) =>
                              setFormValues((current) => ({...current, [field.name]: checked}))
                            }
                          />
                        ) : field.type === "select" ? (
                          <Select
                            value={String(formValues[field.name] ?? "")}
                            onChange={(value) =>
                              setFormValues((current) => ({...current, [field.name]: value}))
                            }
                            options={(field.options ?? []).map((option) => ({
                              value: option,
                              label: option,
                            }))}
                          />
                        ) : (
                          <Input
                            type={field.type === "number" ? "number" : "text"}
                            value={String(formValues[field.name] ?? "")}
                            onChange={(event) =>
                              setFormValues((current) => ({
                                ...current,
                                [field.name]: event.target.value,
                              }))
                            }
                          />
                        )}
                      </FormItem>
                    ))}
                    <Button type="primary" loading={busy} onClick={() => void submitForm(interaction)}>
                      {t("提交此分支")}
                    </Button>
                  </div>
                </Card>
              ))}
            {detail.delay && (
              <Alert
                type="warning"
                showIcon
                message={t("等待延时结束")}
                description={t("将在 {0} 之后自动续跑。", new Date(detail.delay.resume_at).toLocaleString())}
              />
            )}
            {detail.subflow && (
              <Alert
                type="warning"
                showIcon
                message={t("等待子流程完成")}
                description={t(
                  "子流程：{0} · 执行 {1}",
                  detail.subflow.workflow,
                  detail.subflow.child_execution_id ?? "—",
                )}
              />
            )}
            <Inline>
              <Button
                size="small"
                disabled={busy || detail.status !== "running"}
                onClick={() => void resume(detail.id)}
              >
                {t("续跑")}
              </Button>
              <Button size="small" onClick={() => void refreshDetail(detail.id)}>
                {t("刷新")}
              </Button>
            </Inline>
            <pre className="workflow-diagram">
              {JSON.stringify({nodes: detail.node_outputs, output: detail.output}, null, 2)}
            </pre>
          </div>
        )}
      </Modal>
    </div>
  );
}
