import {
  Button,
  Card,
  Drawer,
  Pagination,
  Progress,
  Select,
  Table,
  Tabs,
  Tag,
  type TableColumnsType,
} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../../api";
import {Timeline} from "../../../features/chat/runs/RunCenter";
import {RunDiff} from "../../../features/chat/runs/RunDiff";
import {EvalDraft} from "../evaluations/EvalDraft";
import {EffectReview} from "./EffectReview";
import {OperationsDashboard} from "./OperationsDashboard";
import {usePreferences} from "../../../preferences/Preferences";
import type {Run, RunEvent} from "../../../types";
import {RunDiagnostics} from "../diagnostics/DiagnosticPanel";
import {DiagnosisJournal} from "../diagnostics/DiagnosisJournal";
import {aggregateMcp, aggregateRuns, reportedTokens} from "./observability";
import "./observability.css";
import "./trace-drawer.css";

const size = 10;
type Health = ReturnType<typeof aggregateMcp>[number];
export default function ObservabilityPage() {
  const {t} = usePreferences();
  const [tab, setTab] = useState("dashboard");
  const [revision, refresh] = useState(0);
  return (
    <div className="workspace-page observability-page">
      <DiagnosisJournal>
        <Overview
          key={revision}
          tab={tab}
          setTab={setTab}
          refresh={<Button onClick={() => refresh((n) => n + 1)}>{t("刷新")}</Button>}
        />
      </DiagnosisJournal>
    </div>
  );
}

function Overview({
  refresh,
  tab,
  setTab,
}: {
  refresh: React.ReactNode;
  tab: string;
  setTab: (key: string) => void;
}) {
  const {t, language} = usePreferences();
  const [runs, setRuns] = useState<Run[] | null>();
  const [health, setHealth] = useState<{items: Health[]; count: number; events: RunEvent[]} | null>();
  const [model, choose] = useState("");
  const [error, filter] = useState<string | null>();
  const [page, move] = useState(1);
  const [errorPage, setErrorPage] = useState(1);
  const [selected, open] = useState<Run>();
  useEffect(() => {
    let active = true;
    api
      .runs({limit: 100, offset: 0})
      .then((data) => {
        if (active) setRuns(data.items);
      })
      .catch(() => {
        if (active) setRuns(null);
      });
    api
      .runLogs({runId: "", eventType: "tool.result", limit: 200, offset: 0})
      .then((data) => {
        if (active)
          setHealth({items: aggregateMcp(data.items), count: data.items.length, events: data.items});
      })
      .catch(() => {
        if (active) setHealth(null);
      });
    return () => {
      active = false;
    };
  }, []);
  const models = Array.from(new Set((runs ?? []).map((r) => r.model).filter((m): m is string => !!m)));
  const sample = (runs ?? []).filter((r) => !model || r.model === model);
  const stats = aggregateRuns(sample);
  const peak = Math.max(1, ...stats.days.map(([, d]) => d.tokens));
  const visible =
    error === undefined
      ? sample
      : sample.filter((r) => r.status === "failed" && (r.error_code || null) === error);
  const fmt = (n: number | null) => (n === null ? "—" : n.toLocaleString(language));
  const percent = (v: number | null) => (v === null ? "—" : v + "%");
  const millis = (v: number | null) => (v === null ? "—" : fmt(v) + " ms");
  const metrics = [
    [t("运行成功率"), percent(stats.rate), t("失败 {0} 次，分母仅含成功和失败", stats.failed)],
    [t("平均耗时"), millis(stats.mean), t("有效耗时样本 {0} 次", stats.timed)],
    [t("上报 Token 合计"), fmt(stats.tokens), t("已上报 {0} / {1} 次", stats.covered, sample.length)],
    [
      t("工具调用次数"),
      fmt(sample.reduce((n, r) => n + r.tool_calls, 0)),
      t("当前样本 {0} 次运行", sample.length),
    ],
  ];
  const columns: TableColumnsType<Run> = [
    {
      title: t("运行 ID"),
      dataIndex: "id",
      render: (_, r) => (
        <Button type="link" onClick={() => open(r)}>
          {r.id.slice(-12)}
        </Button>
      ),
    },
    {
      title: t("开始时间"),
      dataIndex: "started_at",
      render: (_, r) => new Date(r.started_at).toLocaleString(language),
    },
    {title: t("模型"), dataIndex: "model", render: (_, r) => r.model ?? "—"},
    {
      title: t("状态"),
      dataIndex: "status",
      render: (_, r) => (
        <Tag color={r.status === "failed" ? "red" : r.status === "succeeded" ? "green" : "blue"}>
          {r.status}
        </Tag>
      ),
    },
    {title: "Token", key: "usage", render: (_, r) => fmt(reportedTokens(r))},
    {title: t("错误码"), dataIndex: "error_code", render: (_, r) => r.error_code ?? "—"},
  ];
  const serviceColumns: TableColumnsType<Health> = [
    {title: t("MCP 服务"), dataIndex: "server"},
    {title: t("调用次数"), dataIndex: "total"},
    {title: t("失败次数"), dataIndex: "failed"},
    {title: t("成功率"), dataIndex: "rate", render: (_, s) => percent(s.rate)},
    {title: t("平均耗时"), dataIndex: "mean", render: (_, s) => millis(s.mean)},
    {title: "P95", dataIndex: "p95", render: (_, s) => millis(s.p95)},
    {title: t("耗时样本"), dataIndex: "count"},
  ];
  const runStatus =
    runs === null ? (
      <p role="alert">{t("运行数据读取失败，请刷新重试。")}</p>
    ) : runs === undefined ? (
      <p role="status">{t("正在加载运行数据…")}</p>
    ) : !runs.length ? (
      <p>{t("暂无运行记录")}</p>
    ) : null;
  const toolbar = (
    <div className="obs-head obs-section">
      <div>
        <small>{t("最近 {0} 次可见运行", runs?.length ?? 0)}</small>
      </div>
      <Select
        aria-label={t("筛选运行模型")}
        value={model}
        options={[{label: t("全部模型"), value: ""}, ...models.map((m) => ({label: m, value: m}))]}
        onChange={(v) => {
          choose(String(v));
          move(1);
          filter(undefined);
        }}
      />
    </div>
  );
  return (
    <>
      <Tabs
        className="obs-tabs"
        lazy
        activeKey={tab}
        onChange={setTab}
        tabBarExtraContent={refresh}
        items={[
          {
            key: "dashboard",
            label: t("综合驾驶舱"),
            children: <OperationsDashboard health={health ? health.items : health} />,
          },
          {
            key: "diagnostics",
            label: t("运行样本诊断"),
            children: runStatus ?? (
              <>
                {toolbar}
                <div className="obs-metrics">
                  {metrics.map(([label, value, detail]) => (
                    <Card size="small" key={label}>
                      <small>{label}</small>
                      <strong>{value}</strong>
                      <small>{detail}</small>
                    </Card>
                  ))}
                </div>
                <RunDiagnostics runs={sample} events={health?.events} open={open} />
                <div className="obs-pair">
                  <Card size="small" title={t("模型 Token 趋势")}>
                    <small>{t("按本地日期汇总，最多展示七个有运行的日期。")}</small>
                    {stats.days.map(([day, d]) => (
                      <div className="obs-day" key={day}>
                        <span>{new Date(day).toLocaleDateString(language)}</span>
                        <Progress size="small" showInfo={false} percent={(100 * d.tokens) / peak} />
                        <strong>{d.covered ? fmt(d.tokens) : "—"}</strong>
                        <small>{t("已上报 {0} / {1} 次", d.covered, d.total)}</small>
                      </div>
                    ))}
                  </Card>
                  <Card size="small" title={t("运行异常排行")}>
                    {!stats.errors.length && <small>{t("当前样本没有失败运行。")}</small>}
                    {stats.errors.slice(0, 7).map(([code, n]) => (
                      <div className="obs-head" key={JSON.stringify(code)}>
                        <Button
                          type={error === code ? "primary" : "link"}
                          aria-pressed={error === code}
                          onClick={() => {
                            filter(code);
                            setErrorPage(1);
                          }}
                        >
                          {code ?? t("未记录错误码")}
                        </Button>
                        <strong>{t("{0} 次失败", n)}</strong>
                      </div>
                    ))}
                  </Card>
                </div>
              </>
            ),
          },
          {
            key: "recent",
            label: t("最近运行"),
            children: runStatus ?? (
              <>
                {toolbar}
                <Card size="small">
                  <RunDiff items={sample} />
                  <Table<Run>
                    rowKey="id"
                    columns={columns}
                    size="small"
                    scroll={{x: 780}}
                    dataSource={sample.slice((page - 1) * size, page * size)}
                    aria-label={t("最近运行")}
                  />
                  {sample.length > size && (
                    <Pagination
                      total={sample.length}
                      current={page}
                      pageSize={size}
                      pageSizeOptions={[size]}
                      onChange={move}
                    />
                  )}
                </Card>
              </>
            ),
          },
          {
            key: "mcp",
            label: t("MCP 健康概览"),
            children: (
              <Card size="small">
                {health === null ? (
                  <p role="alert">{t("工具结果读取失败，请刷新重试。")}</p>
                ) : health === undefined ? (
                  <p role="status">{t("正在加载工具结果…")}</p>
                ) : (
                  <>
                    <small>
                      {t("最近 {0} 条工具结果，不受模型筛选影响。耗时含网关处理。", health.count)}
                    </small>
                    {health.items.length ? (
                      <Table<Health>
                        rowKey="server"
                        columns={serviceColumns}
                        size="small"
                        scroll={{x: 670}}
                        dataSource={health.items}
                        aria-label={t("MCP 健康概览")}
                      />
                    ) : (
                      <p>{t("没有可识别的 MCP 执行记录。")}</p>
                    )}
                  </>
                )}
              </Card>
            ),
          },
        ]}
      />
      {error !== undefined && (
        <Drawer
          open
          placement="right"
          width="min(960px, 100vw)"
          title={
            <>
              {t("运行异常排行")} · {error ?? t("未记录错误码")}
            </>
          }
          onClose={() => filter(undefined)}
        >
          <Table<Run>
            rowKey="id"
            columns={columns}
            size="small"
            scroll={{x: 780}}
            dataSource={visible.slice((errorPage - 1) * size, errorPage * size)}
            aria-label={t("运行异常排行")}
          />
          {visible.length > size && (
            <Pagination
              total={visible.length}
              current={errorPage}
              pageSize={size}
              pageSizeOptions={[size]}
              onChange={setErrorPage}
            />
          )}
        </Drawer>
      )}
      {selected && (
        <Drawer
          open
          placement="right"
          key={selected.id}
          className="obs-trace-drawer"
          width="min(820px, 100vw)"
          title={t("执行轨迹 · {0}", selected.id)}
          onClose={() => open(undefined)}
        >
          <div className="obs-trace-stack">
            {selected.finished_at && selected.agent_id && <EffectReview runId={selected.id} />}
            <Timeline run={selected} />
            {selected.status === "failed" && <EvalDraft run={selected} />}
          </div>
        </Drawer>
      )}
    </>
  );
}
