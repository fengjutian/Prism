import type {TagColor} from "@ui/kit";
import {useCallback, useEffect, useState} from "react";
import {Button, Card, Descriptions, Empty, Input, Select, Table, Tag, Typography} from "@ui/kit";
import type {TableColumnsType} from "@ui/kit";
import {api} from "../../api";
import {FileCheckpoints} from "./FileCheckpoints";
import type {Agent, ContextBreakdown, Run, RunEvent} from "../../types";
import {shortId, time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

/** 上下文占用的字符口径分项（预算口径）。 */
const CONTEXT_SEGMENTS = [
  ["system_chars", "系统提示与注入"],
  ["history_chars", "对话历史"],
  ["tool_result_chars", "工具结果"],
  ["overhead_chars", "结构开销"],
  ["tool_spec_chars", "工具定义"],
] as const;

/** 同一份占用的 token 估算口径分项（与上面一一对应）。 */
const CONTEXT_SEGMENTS_TOKENS = [
  ["system_tokens", "系统提示与注入"],
  ["history_tokens", "对话历史"],
  ["tool_result_tokens", "工具结果"],
  ["overhead_tokens", "结构开销"],
  ["tool_spec_tokens", "工具定义"],
] as const;

/** 服务端认的三种状态；列表与筛选用同一套字面量，不另造中文别名。 */
const STATUSES = ["running", "succeeded", "failed"] as const;
/**
 * 「不限」的哨兵值。
 *
 * kit 的 Select 把 `value=""` 当成「没选」并显示 placeholder，
 * 所以「全部」不能直接绑空串——那样下拉框上会一直写着「请选择」。
 */
const ALL = "__all__";
const RUN_PAGE_SIZES = [10, 20, 50, 100];
const DEFAULT_RUN_PAGE_SIZE = 20;
const EVENT_PAGE_SIZE = 20;

/** 缺字段时显示「—」，不显示 0——「不知道」不是「零」。 */
function orDash(value: unknown): string {
  return typeof value === "number" ? String(value) : "—";
}

/**
 * 从运行事件里取出上下文分解。
 *
 * payload 来自服务端，字段可能缺（比如服务端没开启 token 估算），
 * 所以这里只认「长得像分解」的那份，其余一律当作没有。
 */
function asContextBreakdown(value: unknown): ContextBreakdown | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Partial<ContextBreakdown>;
  if (typeof record.request_chars !== "number" || typeof record.used_chars !== "number") return null;
  return record as ContextBreakdown;
}

function statusColor(status: string): TagColor {
  if (status === "succeeded") return "success";
  if (status === "failed") return "error";
  return "default";
}

/** 运行耗时：未结束或时间戳异常时给「—」，不硬算出一个负数。 */
function duration(run: Run): string {
  if (!run.finished_at) return "—";
  const ms = new Date(run.finished_at).getTime() - new Date(run.started_at).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const minutes = Math.floor(ms / 60_000);
  return `${minutes}m ${Math.round((ms % 60_000) / 1000)}s`;
}

/**
 * 分页条：只做「上一页 / 下一页 + 页码 + 每页条数」。
 *
 * 页码由 offset/limit 推导，不单独存一份 state——两份状态迟早会对不上。
 * 越界（比如筛选后总数变少）由调用方回到最后一页。
 */
function Pager({
  total,
  limit,
  offset,
  onChange,
  onLimitChange,
}: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
  onLimitChange?: (limit: number) => void;
}) {
  const {t} = usePreferences();
  const pages = Math.max(1, Math.ceil(total / limit));
  const current = Math.min(pages, Math.floor(offset / limit) + 1);
  return (
    <div className="ui-pager">
      <Typography.Text type="secondary">{t("共 {0} 条", total)}</Typography.Text>
      {onLimitChange && (
        <Select
          size="small"
          value={limit}
          aria-label={t("每页条数")}
          onChange={(value) => onLimitChange(Number(value))}
          options={RUN_PAGE_SIZES.map((size) => ({value: size, label: t("{0} 条/页", size)}))}
        />
      )}
      <div className="ui-pager-pages">
        <Button size="small" disabled={current <= 1} onClick={() => onChange((current - 2) * limit)}>
          {t("上一页")}
        </Button>
        <Typography.Text>{t("第 {0} / {1} 页", current, pages)}</Typography.Text>
        <Button size="small" disabled={current >= pages} onClick={() => onChange(current * limit)}>
          {t("下一页")}
        </Button>
      </div>
    </div>
  );
}

export function RunsPanel({agents, onError}: {agents: Agent[]; onError: (err: unknown) => void}) {
  const {t, language} = usePreferences();
  const [runs, setRuns] = useState<Run[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [limit, setLimit] = useState(DEFAULT_RUN_PAGE_SIZE);
  const [agentId, setAgentId] = useState("");
  const [status, setStatus] = useState("");
  const [keyword, setKeyword] = useState("");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<Run | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [eventTotal, setEventTotal] = useState(0);
  const [eventOffset, setEventOffset] = useState(0);
  // 刷新时连事件一起重拉：列表刷新了、下面还停在旧事件流会很怪。
  const [tick, setTick] = useState(0);

  const latestContext = events
    .filter((event) => event.type === "model.request" && event.payload.context)
    .at(-1)?.payload.context;
  const context = asContextBreakdown(latestContext);
  // token 字段整组缺失＝服务端没开估算：这时不铺一张全是「—」的表。
  const hasTokens = context
    ? CONTEXT_SEGMENTS_TOKENS.some(([key]) => typeof context[key] === "number")
    : false;
  const filtered = Boolean(agentId || status || query);

  const agentName = useCallback(
    (id: string | null | undefined) => {
      if (!id) return "";
      return agents.find((item) => item.id === id)?.name ?? shortId(id);
    },
    [agents],
  );

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const page = await api.runs({
        limit,
        offset,
        agent_id: agentId || undefined,
        status: status || undefined,
        q: query || undefined,
      });
      setRuns(page.items);
      setTotal(page.total);
      // 筛选后总数变少时当前页可能已经越界：退回最后一页，别停在空白页。
      if (page.items.length === 0 && offset > 0 && page.total > 0) {
        setOffset(Math.floor((page.total - 1) / limit) * limit);
      }
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
    }
  }, [agentId, status, query, limit, offset, onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: tick 是运行事件的手动刷新信号
  useEffect(() => {
    const runId = selected?.id;
    if (!runId) return;
    let stale = false;
    api
      .runEvents(runId, {limit: EVENT_PAGE_SIZE, offset: eventOffset})
      .then((page) => {
        if (stale) return;
        setEvents(page.items);
        setEventTotal(page.total);
      })
      .catch((err) => {
        if (!stale) onError(err);
      });
    return () => {
      stale = true;
    };
  }, [selected?.id, eventOffset, tick, onError]);

  function open(run: Run) {
    setSelected(run);
    setEventOffset(0);
  }

  /** 换筛选条件一律回到第一页：留在第 3 页看新条件的结果没有意义。 */
  function changeAgent(value: string) {
    setAgentId(value);
    setOffset(0);
  }
  function changeStatus(value: string) {
    setStatus(value);
    setOffset(0);
  }
  function submitSearch() {
    setQuery(keyword.trim());
    setOffset(0);
  }

  const columns: TableColumnsType<Run> = [
    {
      title: t("状态"),
      dataIndex: "status",
      width: 104,
      render: (value) => <Tag color={statusColor(String(value))}>{String(value)}</Tag>,
    },
    {
      title: t("运行"),
      dataIndex: "id",
      width: 170,
      render: (value) => <Typography.Text code>{shortId(String(value))}</Typography.Text>,
    },
    {
      title: t("Agent"),
      dataIndex: "agent_id",
      width: 150,
      ellipsis: true,
      render: (value) => agentName(value as string | null) || "—",
    },
    {title: t("轮次"), dataIndex: "iterations", width: 70, align: "right"},
    {title: t("工具调用"), dataIndex: "tool_calls", width: 90, align: "right"},
    {
      title: t("开始时间"),
      dataIndex: "started_at",
      width: 190,
      render: (value) => time(String(value), language),
    },
    {
      title: t("耗时"),
      dataIndex: "finished_at",
      width: 96,
      align: "right",
      render: (_value, record) => duration(record),
    },
  ];

  const eventColumns: TableColumnsType<RunEvent> = [
    {title: t("序号"), dataIndex: "seq", width: 64},
    {
      title: t("事件"),
      dataIndex: "type",
      width: 180,
      render: (value) => <Typography.Text code>{String(value)}</Typography.Text>,
    },
    {title: t("时间"), dataIndex: "created_at", width: 190, render: (value) => time(String(value), language)},
    {
      title: t("载荷"),
      dataIndex: "payload",
      render: (value) => <pre className="run-payload">{JSON.stringify(value)}</pre>,
    },
  ];

  return (
    <div className="workspace-page runs-page">
      <Card
        size="small"
        title={t("运行记录")}
        extra={
          <Button
            onClick={() => {
              setTick((value) => value + 1);
              void reload();
            }}
          >
            {t("刷新")}
          </Button>
        }
      >
        <div className="run-filters">
          <Select
            value={agentId || ALL}
            aria-label={t("全部 Agent")}
            onChange={(value) => changeAgent(value === ALL ? "" : String(value))}
            options={[
              {value: ALL, label: t("全部 Agent")},
              ...agents.map((item) => ({value: item.id, label: item.name})),
            ]}
          />
          <Select
            value={status || ALL}
            aria-label={t("全部状态")}
            onChange={(value) => changeStatus(value === ALL ? "" : String(value))}
            options={[
              {value: ALL, label: t("全部状态")},
              ...STATUSES.map((value) => ({value, label: value})),
            ]}
          />
          <Input.Search
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder={t("搜索运行 ID 或会话 ID")}
            aria-label={t("搜索运行 ID 或会话 ID")}
            onSearch={submitSearch}
          />
        </div>
        <Table<Run>
          rowKey="id"
          size="small"
          aria-label={t("运行记录")}
          columns={columns}
          dataSource={runs}
          loading={loading}
          scroll={{x: 980}}
          rowClassName={(run) => (selected?.id === run.id ? "run-row row-selected" : "run-row")}
          onRow={(run) => ({onClick: () => open(run)})}
          locale={{
            emptyText: (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  filtered
                    ? t("没有匹配的运行记录，换个筛选条件试试。")
                    : t("还没有运行记录。发一条消息即可产生。")
                }
              />
            ),
          }}
        />
        <Pager
          total={total}
          limit={limit}
          offset={offset}
          onChange={setOffset}
          onLimitChange={(next) => {
            setLimit(next);
            setOffset(0);
          }}
        />
      </Card>

      <Card
        size="small"
        title={selected ? shortId(selected.id) : t("选择一条运行")}
        extra={
          selected && (
            <Tag color={statusColor(selected.status)}>
              {t("{0} · {1} 轮 · {2} 次工具调用", selected.status, selected.iterations, selected.tool_calls)}
            </Tag>
          )
        }
      >
        {selected ? (
          <>
            <FileCheckpoints key={selected.id} runId={selected.id} status={selected.status} />
            <Typography.Paragraph type="secondary">
              {t("会话")} {selected.conversation_id ? shortId(selected.conversation_id) : "—"}
              {" · "}
              {t("模型")} {selected.model ?? "—"}
              {" · "}
              {t("耗时")} {duration(selected)}
            </Typography.Paragraph>
            {selected.error_code && (
              <Typography.Paragraph>
                {t("错误：")}
                <Typography.Text type="danger">{selected.error_code}</Typography.Text>{" "}
                {selected.error_message}
              </Typography.Paragraph>
            )}
            {context && (
              <>
                <Typography.Title level={5}>
                  {t("最近一轮上下文 ·")} {orDash(context.request_chars)} {t("字符")}
                  {" · "}
                  {orDash(context.request_tokens)} {t("token（估算）")}
                </Typography.Title>
                <Descriptions
                  size="small"
                  column={2}
                  bordered
                  items={CONTEXT_SEGMENTS.map(([key, label]) => ({
                    key,
                    label: t(label),
                    children: orDash(context[key]),
                  }))}
                />
                {hasTokens && (
                  <>
                    <Typography.Title level={5}>{t("token 占用（估算）")}</Typography.Title>
                    <Descriptions
                      size="small"
                      column={2}
                      bordered
                      items={CONTEXT_SEGMENTS_TOKENS.map(([key, label]) => ({
                        key,
                        label: t(label),
                        children: orDash(context[key]),
                      }))}
                    />
                  </>
                )}
              </>
            )}
            <Typography.Title level={5}>{t("事件流")}</Typography.Title>
            <Table<RunEvent>
              rowKey="id"
              size="small"
              columns={eventColumns}
              dataSource={events}
              aria-label={t("事件流")}
              locale={{
                emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("该运行没有事件。")} />,
              }}
            />
            {eventTotal > EVENT_PAGE_SIZE && (
              <Pager
                total={eventTotal}
                limit={EVENT_PAGE_SIZE}
                offset={eventOffset}
                onChange={setEventOffset}
              />
            )}
          </>
        ) : (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={t("从上方选择一条运行记录，查看它做过什么。")}
          />
        )}
      </Card>
    </div>
  );
}
