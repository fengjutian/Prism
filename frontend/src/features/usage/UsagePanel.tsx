import {Disclosure, DisclosureSummary} from "@prism/ui";
import {useCallback, useEffect, useState} from "react";
import {Button, Card, Empty, Progress, Select, Table, Tabs, Text} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {api, downloadUsage} from "../../api";
import type {QuotaStatus, UsageBreakdown, UsageBucket, UsageOverview} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./usage.css";

const USAGE_DIMENSIONS = [
  {value: "agent", label: "按 Agent"},
  {value: "model", label: "按模型"},
  {value: "tool", label: "按工具"},
  {value: "provider", label: "按上游"},
] as const;

const USAGE_BUCKETS = [
  {value: "day", label: "按天"},
  {value: "week", label: "按周"},
  {value: "month", label: "按月"},
] as const;

export function UsagePanel({onError}: {onError: (err: unknown) => void}) {
  const {t} = usePreferences();
  const [days, setDays] = useState(30);
  const [bucket, setBucket] = useState("day");
  const [dimension, setDimension] = useState("agent");
  const [exporting, setExporting] = useState(false);
  const [overview, setOverview] = useState<UsageOverview | null>(null);
  const [timeline, setTimeline] = useState<UsageBucket[]>([]);
  const [breakdown, setBreakdown] = useState<UsageBreakdown[]>([]);
  const [quota, setQuota] = useState<QuotaStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    setBusy(true);
    try {
      const [total, series, parts, quotaState] = await Promise.all([
        api.usageOverview(days),
        api.usageTimeline(days, bucket),
        api.usageBreakdown(days, dimension),
        api.usageQuota(),
      ]);
      setOverview(total);
      setTimeline(series);
      setBreakdown(parts);
      setQuota(quotaState);
    } catch (err) {
      onError(err);
    } finally {
      setLoading(false);
      setBusy(false);
    }
  }, [days, bucket, dimension, onError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  // 金额在接口里是整数微单位（1e-6 币种单位），展示时换成两位小数
  const currency = overview?.currency ?? "USD";
  const money = (micros: number, unit: string = currency) => `${(micros / 1_000_000).toFixed(2)} ${unit}`;
  // 一年按天分桶会有三百多行，界面只画最近的一段
  const visible = timeline.length > 60 ? timeline.slice(-60) : timeline;
  const maxRuns = Math.max(1, ...visible.map((item) => item.runs));
  const peak = timeline.reduce<UsageBucket | undefined>(
    (highest, item) => (!highest || item.runs > highest.runs ? item : highest),
    undefined,
  );
  const periods = [...timeline].reverse();
  const successRate = overview?.runs ? `${((overview.succeeded / overview.runs) * 100).toFixed(1)}%` : "—";
  const dimensionLabel = USAGE_DIMENSIONS.find((item) => item.value === dimension)?.label ?? t("分解");

  async function exportTimeline() {
    setExporting(true);
    try {
      await downloadUsage(days, bucket);
    } catch (err) {
      onError(err);
    } finally {
      setExporting(false);
    }
  }

  const columns: TableColumnsType<UsageBreakdown> = [
    {
      title: t("名称"),
      dataIndex: "label",
      key: "label",
      render: (value: string, item) => (
        <span className="usage-breakdown-name">
          <strong>{value}</strong>
          {dimension === "agent" && <Text type="secondary">{item.key.slice(0, 8)}</Text>}
        </span>
      ),
    },
    {title: t("运行"), dataIndex: "runs", key: "runs", width: 100, align: "right"},
    {title: t("工具调用"), dataIndex: "tool_calls", key: "tool_calls", width: 120, align: "right"},
    {
      title: t("金额"),
      dataIndex: "cost_micros",
      key: "cost_micros",
      width: 150,
      align: "right",
      render: (value: number, item: UsageBreakdown) =>
        value > 0 ? <span>{money(value, item.currency)}</span> : <Text type="secondary">{t("未定价")}</Text>,
    },
    {
      title: t("错误"),
      dataIndex: "errors",
      key: "errors",
      width: 100,
      align: "right",
      render: (value: number) =>
        value ? <Text type="danger">{value}</Text> : <Text type="secondary">0</Text>,
    },
    {
      title: t("平均耗时"),
      dataIndex: "avg_duration_ms",
      key: "avg_duration_ms",
      width: 120,
      align: "right",
      render: (value: number) => <Text type="secondary">{(value / 1000).toFixed(1)}s</Text>,
    },
  ];

  return (
    <div className="workspace-page usage-page" aria-busy={busy}>
      <Card size="small">
        <div className="usage-filters">
          <div className="usage-filter">
            <label className="muted" htmlFor="usage-days">
              {t("时间范围")}
            </label>
            <Select
              id="usage-days"
              value={days}
              style={{width: "100%"}}
              onChange={(value) => setDays(Number(value))}
              options={[7, 30, 90, 365].map((value) => ({value, label: t("最近 {0} 天", value)}))}
            />
          </div>
          <div className="usage-filter">
            <label className="muted" htmlFor="usage-bucket">
              {t("时间粒度")}
            </label>
            <Select
              id="usage-bucket"
              value={bucket}
              style={{width: "100%"}}
              onChange={setBucket}
              options={USAGE_BUCKETS.map((item) => ({value: item.value, label: t(item.label)}))}
            />
          </div>
          <div className="usage-filter">
            <label className="muted" htmlFor="usage-dimension">
              {t("分解维度")}
            </label>
            <Select
              id="usage-dimension"
              value={dimension}
              style={{width: "100%"}}
              onChange={setDimension}
              options={USAGE_DIMENSIONS.map((item) => ({value: item.value, label: t(item.label)}))}
            />
          </div>
          <div className="usage-actions">
            <Button onClick={() => void reload()} disabled={busy}>
              {t("刷新")}
            </Button>
            <Button loading={exporting} onClick={() => void exportTimeline()}>
              {exporting ? t("导出中…") : t("导出用量趋势 XLSX")}
            </Button>
          </div>
        </div>
      </Card>

      {overview ? (
        <Tabs
          className="workspace-tabs usage-tabs"
          lazy
          items={[
            {
              key: "usage-overview",
              label: t("用量概览"),
              children: (
                <Card size="small">
                  <div className="stat-grid">
                    <div className="stat">
                      <b>{overview.runs}</b>
                      <small>{t("运行次数")}</small>
                    </div>
                    <div className="stat">
                      <b>{overview.succeeded}</b>
                      <small>{t("成功")}</small>
                    </div>
                    <div className="stat">
                      <b className={overview.failed ? "no" : ""}>{overview.failed}</b>
                      <small>{t("失败")}</small>
                    </div>
                    <div className="stat">
                      <b>{overview.tool_calls}</b>
                      <small>{t("工具调用")}</small>
                    </div>
                    <div className="stat">
                      <b>{(overview.avg_duration_ms / 1000).toFixed(1)}s</b>
                      <small>{t("平均耗时")}</small>
                    </div>
                    <div className="stat">
                      <b>{overview.agents}</b>
                      <small>{t("活跃 Agent")}</small>
                    </div>
                    <div className="stat">
                      <b>{money(overview.cost_micros)}</b>
                      <small>{t("金额")}</small>
                    </div>
                    <div className="stat">
                      <b>{Math.round(overview.cost_coverage * 100)}%</b>
                      <small>{t("计费覆盖")}</small>
                    </div>
                  </div>
                  <div className="usage-tokens">
                    <Text type="secondary">
                      {t("输入 token")} {overview.prompt_tokens} · {t("输出 token")}{" "}
                      {overview.completion_tokens} · {t("token 覆盖")}{" "}
                      {Math.round(overview.usage_coverage * 100)}% · {t("日配额")}{" "}
                      {overview.daily_run_quota || t("不限")} {t("次")}
                    </Text>
                  </div>

                  {quota ? (
                    <div style={{marginTop: 10}}>
                      <Text type="secondary">
                        {t("token 配额")}（{quota.window_kind}）· {t("已用")} {quota.used_tokens} /{" "}
                        {quota.limit_tokens}
                        {quota.reserved_tokens > 0 ? ` · ${t("预留中")} ${quota.reserved_tokens}` : ""}
                        {" · "}
                        {t("重置时间")} {new Date(quota.resets_at).toLocaleString()}
                      </Text>
                      <Progress
                        percent={Math.min(
                          100,
                          Math.round((quota.used_tokens / Math.max(1, quota.limit_tokens)) * 100),
                        )}
                        size="small"
                        status={quota.used_tokens >= quota.limit_tokens ? "exception" : "normal"}
                      />
                    </div>
                  ) : null}

                  <Disclosure className="usage-billing-note">
                    <DisclosureSummary>{t("计费说明")}</DisclosureSummary>
                    {t(
                      "金额只统计 token 已上报、且价格表里有这个模型的运行；覆盖率低于 100% 时，金额是下限而不是全部花费。价格表由 MODEL_PRICES 配置。",
                    )}
                  </Disclosure>
                </Card>
              ),
            },

            {
              key: "usage-trends",
              label: t("运行趋势"),
              children: (
                <Card size="small">
                  <div className="stat-grid">
                    <div className="stat">
                      <b>{overview.runs}</b>
                      <small>{t("运行次数")}</small>
                    </div>
                    <div className="stat">
                      <b>{successRate}</b>
                      <small>{t("成功率（占全部运行）")}</small>
                    </div>
                    <div className="stat">
                      <b>{overview.failed}</b>
                      <small>{t("失败")}</small>
                    </div>
                    <div className="stat">
                      <b>{peak?.runs ?? 0}</b>
                      <small>
                        {t("单期峰值")}
                        {peak && peak.runs > 0 && ` · ${peak.key}`}
                      </small>
                    </div>
                  </div>
                  <div className="usage-trend-legend">
                    <span>{t("运行次数")}</span>
                    <span>
                      <i className="usage-chart-failed" />
                      {t("失败")}
                    </span>
                    <span>
                      <i className="usage-chart-rest" />
                      {t("其余运行")}
                    </span>
                    {visible.length > 0 && (
                      <span>
                        {visible[0].key} — {visible[visible.length - 1].key}
                      </span>
                    )}
                  </div>
                  {visible.some((item) => item.runs > 0) ? (
                    <ul className="usage-chart">
                      {visible.map((item) => {
                        const label = `${item.key} · ${t("运行次数")} ${item.runs} · ${t("成功")} ${item.succeeded} · ${t("失败")} ${item.failed}`;
                        return (
                          <li key={item.key} aria-label={label}>
                            <span
                              className="usage-chart-bar"
                              data-empty={item.runs === 0}
                              style={{height: `${(item.runs / maxRuns) * 100}%`}}
                            >
                              {item.failed > 0 && (
                                <span
                                  className="usage-chart-failed"
                                  style={{height: `${(item.failed / Math.max(1, item.runs)) * 100}%`}}
                                />
                              )}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("窗口内没有运行记录。")} />
                  )}
                  <h3 className="usage-period-heading">{t("逐期统计")}</h3>
                  <Table<UsageBucket>
                    rowKey="key"
                    size="small"
                    dataSource={periods}
                    pagination={{
                      pageSize: 10,
                      pageSizeOptions: [10, 20, 50],
                      showTotal: (total) => t("共 {0} 条", total),
                    }}
                    scroll={{x: 760}}
                    columns={[
                      {title: t("统计周期"), dataIndex: "key"},
                      {title: t("运行次数"), dataIndex: "runs"},
                      {title: t("成功"), dataIndex: "succeeded"},
                      {title: t("失败"), dataIndex: "failed"},
                      {title: t("工具调用"), dataIndex: "tool_calls"},
                      {title: t("输入 token"), dataIndex: "prompt_tokens"},
                      {title: t("输出 token"), dataIndex: "completion_tokens"},
                      {
                        title: t("金额"),
                        dataIndex: "cost_micros",
                        render: (value: number, item: UsageBucket) =>
                          item.runs_with_cost > 0 ? money(value, item.currency) : "—",
                      },
                      {
                        title: t("平均耗时"),
                        dataIndex: "avg_duration_ms",
                        render: (value: number, item: UsageBucket) =>
                          item.runs > 0 ? `${(value / 1000).toFixed(1)}s` : "—",
                      },
                    ]}
                  />
                </Card>
              ),
            },

            {
              key: "usage-breakdown",
              label: t("分解"),
              children: (
                <Card size="small" className="usage-breakdown">
                  <h3 className="usage-breakdown-heading">{t(dimensionLabel)}</h3>
                  <Table<UsageBreakdown>
                    rowKey="key"
                    size="small"
                    columns={columns}
                    dataSource={breakdown}
                    loading={loading}
                    pagination={{
                      pageSize: 10,
                      pageSizeOptions: [10, 20, 50],
                      showTotal: (total) => t("共 {0} 条", total),
                    }}
                    scroll={{x: 820}}
                    locale={{
                      emptyText: (
                        <Empty
                          image={Empty.PRESENTED_IMAGE_SIMPLE}
                          description={t("窗口内没有可分解的记录。")}
                        />
                      ),
                    }}
                  />
                </Card>
              ),
            },
          ]}
        />
      ) : (
        <Card>
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={t(loading ? "加载中…" : "没有用量数据。")}
          />
        </Card>
      )}
    </div>
  );
}
