import {useState} from "react";
import {App, AutoComplete, Button, Empty, Inline, Input, Select, Table, Tag, Tooltip} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {RefreshCw, Search} from "lucide-react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent, AgentTool} from "../../types";

interface Props {
  agents: Agent[];
  agentId: string;
  onAgent: (id: string) => void;
  tools: AgentTool[];
  writable: boolean;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  reload: (id: string) => Promise<AgentTool[] | undefined>;
  initialQuery: string;
}

function status(tool: AgentTool) {
  if (!tool.enabled) return "off";
  if (tool.policy_blocked) return "blocked";
  return tool.allowed ? "allow" : "deny";
}

function group(tool: AgentTool) {
  return tool.name.includes(".") ? tool.name.split(".")[0] : "";
}

export function ToolAccessPanel({
  agents,
  agentId,
  onAgent,
  tools,
  writable,
  busy,
  setBusy,
  reload,
  initialQuery,
}: Props) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [agentQuery, setAgentQuery] = useState<string>();
  const options = agents.map((agent) => ({
    id: agent.id,
    value: agents.some((other) => other.id !== agent.id && other.name === agent.name)
      ? t("{0}（{1}）", agent.name, agent.id)
      : agent.name,
  }));
  const activeName = options.find((option) => option.id === agentId)?.value ?? "";
  const agentSearch = agentQuery?.trim().toLowerCase();
  const [query, search] = useState(initialQuery);
  const [filter, select] = useState("all");
  const [family, choose] = useState("*");
  const [selected, check] = useState<string[]>([]);
  const [issues, report] = useState<string[]>([]);
  const keyword = query.trim().toLowerCase();
  const groups = Array.from(new Set(tools.map(group))).sort();
  const counts = tools.reduce<Record<string, number>>((acc, row) => {
    const key = status(row);
    acc[key] = (acc[key] ?? 0) + 1;
    return acc;
  }, {});
  const visible = tools.filter(
    (row) =>
      (filter === "all" || filter === status(row)) &&
      (family === "*" || family === group(row)) &&
      [row.name, row.description, row.execution_type, row.reason].some((value) =>
        value?.toLowerCase().includes(keyword),
      ),
  );
  const editable = (row: AgentTool) => row.enabled && !row.policy_blocked;
  const selectedRows = visible.filter((row) => selected.includes(row.name) && editable(row));
  const allow = selectedRows.filter((row) => !row.allowed);
  const deny = selectedRows.filter((row) => row.allowed);
  function clear() {
    check([]);
    choose("*");
    search("");
    select("all");
  }
  async function apply(rows: AgentTool[], effect: "allow" | "deny") {
    if (busy || !agentId || !activeName || !writable || !rows.length) return;
    const names = rows.map((row) => row.name);
    setBusy(true);
    report([]);
    try {
      await api.changeToolAccess(agentId, names, effect);
      const latest = await reload(agentId);
      if (!latest) {
        message.warning(t("授权规则已保存，但刷新失败"));
        return;
      }
      const failed = names.filter(
        (name) =>
          !latest.some((item) => item.name === name && item.enabled && item.allowed === (effect === "allow")),
      );
      check([]);
      report(failed);
      if (failed.length) {
        message.warning(
          t("实际生效 {0}/{1} 项，请查看未生效原因", names.length - failed.length, names.length),
        );
      } else {
        message.success(
          effect === "allow" ? t("已允许 {0} 个工具", names.length) : t("已拒绝 {0} 个工具", names.length),
        );
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : t("授权规则保存失败"));
    } finally {
      setBusy(false);
    }
  }
  const columns: TableColumnsType<AgentTool> = [
    {
      title: t("工具"),
      key: "name",
      render: (_, row) => (
        <div className="access-name">
          <b>{row.name}</b>
          <Tooltip title={row.description}>
            <span className="muted">{row.description}</span>
          </Tooltip>
        </div>
      ),
    },
    {
      title: t("状态"),
      key: "status",
      width: 112,
      render: (_, row) =>
        !row.enabled ? (
          <Tag>{t("已停用")}</Tag>
        ) : row.policy_blocked ? (
          <Tag color="warning">{t("受限制")}</Tag>
        ) : row.allowed ? (
          <Tag color="success">{t("已放行")}</Tag>
        ) : (
          <Tag>{t("未放行")}</Tag>
        ),
    },
    {
      title: t("裁决原因"),
      key: "reason",
      render: (_, row) => (
        <div className="access-reason">
          {issues.includes(row.name) && <Tag color="warning">{t("未生效")}</Tag>}
          {row.reason}
        </div>
      ),
    },
    {
      title: t("授权"),
      key: "action",
      align: "right",
      width: 105,
      render: (_, row) =>
        !writable || !editable(row) ? (
          <span className="muted">—</span>
        ) : (
          <Button
            size="small"
            disabled={busy}
            danger={row.allowed}
            aria-label={row.allowed ? t("拒绝使用 {0}", row.name) : t("允许使用 {0}", row.name)}
            onClick={() => void apply([row], row.allowed ? "deny" : "allow")}
          >
            {row.allowed ? t("拒绝") : t("允许")}
          </Button>
        ),
    },
  ];
  return (
    <section className="access-panel">
      <div className="policy-toolbar">
        <AutoComplete
          id="agent-select"
          aria-label={t("选择智能体")}
          placeholder={t("搜索智能体")}
          value={agentQuery ?? activeName}
          disabled={busy}
          className="access-agent"
          onFocus={(event) => event.currentTarget.select()}
          onBlur={() => setAgentQuery(undefined)}
          onChange={setAgentQuery}
          onSelect={(value) => {
            const target = options.find((option) => option.value === value);
            setAgentQuery(undefined);
            if (target) onAgent(target.id);
          }}
          options={options.filter(
            (option) =>
              !agentSearch ||
              option.value.toLowerCase().includes(agentSearch) ||
              option.id.toLowerCase().includes(agentSearch),
          )}
        />
        <div className="access-search">
          <Input
            allowClear
            prefix={<Search size={15} />}
            value={query}
            aria-label={t("搜索工具")}
            placeholder={t("搜索工具名称、描述或类型")}
            onChange={(e) => {
              search(e.target.value);
              check([]);
            }}
          />
        </div>
        <Select
          aria-label={t("工具分组")}
          value={family || "__other"}
          style={{width: 164}}
          options={[
            {value: "*", label: t("全部分组")},
            ...groups.map((value) => ({value: value || "__other", label: value || t("其他")})),
          ]}
          onChange={(value) => {
            choose(value === "__other" ? "" : value);
            check([]);
          }}
        />
        <Button
          icon={<RefreshCw size={15} />}
          aria-label={t("刷新")}
          disabled={busy}
          onClick={() => {
            check([]);
            report([]);
            void reload(agentId);
          }}
        />
      </div>
      <div className="access-actions">
        <Inline size={6} wrap>
          {[
            ["all", t("全部工具")],
            ["allow", t("已放行")],
            ["deny", t("未放行")],
            ["blocked", t("受限制")],
            ["off", t("已停用")],
          ].map(([value, label]) => (
            <Button
              key={value}
              size="small"
              type={filter === value ? "primary" : "default"}
              aria-pressed={filter === value}
              onClick={() => {
                select(value);
                check([]);
              }}
            >
              {label} {value === "all" ? tools.length : (counts[value] ?? 0)}
            </Button>
          ))}
        </Inline>
        {selectedRows.length > 0 && writable ? (
          <Inline wrap size={6}>
            <span>{t("已选 {0} 项", selectedRows.length)}</span>
            <Button size="small" disabled={busy || !allow.length} onClick={() => void apply(allow, "allow")}>
              {t("批量允许")} ({allow.length})
            </Button>
            <Button
              size="small"
              danger
              disabled={busy || !deny.length}
              onClick={() => void apply(deny, "deny")}
            >
              {t("批量拒绝")} ({deny.length})
            </Button>
            <Button size="small" disabled={busy} onClick={() => check([])}>
              {t("取消选择")}
            </Button>
          </Inline>
        ) : (
          <Inline size={6} wrap>
            {(query || family !== "*" || filter !== "all") && (
              <Button size="small" onClick={clear}>
                {t("清除筛选")}
              </Button>
            )}
            {writable && visible.some(editable) && (
              <Button
                size="small"
                disabled={busy}
                onClick={() => check(visible.filter(editable).map((row) => row.name))}
              >
                {t("选择可修改的 {0} 项", visible.filter(editable).length)}
              </Button>
            )}
          </Inline>
        )}
      </div>
      <Table<AgentTool>
        rowKey="name"
        size="small"
        rowSelection={
          writable
            ? {
                selectedRowKeys: selected,
                onChange: (keys) => check(keys),
                getCheckboxProps: (row) => ({disabled: busy || !editable(row)}),
              }
            : undefined
        }
        columns={columns}
        dataSource={visible}
        pagination={false}
        scroll={{x: 680, y: "max(280px, calc(100dvh - 405px))"}}
        locale={{emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("没有匹配的工具")} />}}
      />
    </section>
  );
}
