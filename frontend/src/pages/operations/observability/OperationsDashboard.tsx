import {Card, Progress, Select, Spin, Tag} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../../api";
import {CostDiagnostic, QualityDiagnostic} from "../diagnostics/DiagnosticPanel";
import {usePreferences} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import {useWorkspace} from "../../../stores/workspace";
import type {UsageOverview} from "../../../types";
import {
  evaluationSeries,
  type Job,
  type ServiceSample,
  type Summary,
  toolTotals,
  usageTotals,
} from "./dashboardMetrics";

const percent = (value: number | null) => (value === null ? "—" : `${value}%`);

export function OperationsDashboard({health}: {health?: ServiceSample[] | null}) {
  const {t, language} = usePreferences();
  const me = useAuth((s) => s.me);
  const [days, setDays] = useState(7);
  const tools = health && toolTotals(health);
  return (
    <>
      <header className="obs-head obs-section">
        <div>
          <small>{t("运行样本与工具结果分别统计，刷新可获取最新数据。")}</small>
        </div>
        <Select
          aria-label={t("用量统计范围")}
          value={String(days)}
          options={[7, 30].map((n) => ({value: String(n), label: t("用量 · 最近 {0} 天", n)}))}
          onChange={(v) => setDays(Number(v))}
        />
      </header>
      <div className="obs-metrics">
        <UsageCards key={days} days={days} />
        <Card size="small" loading={health === undefined}>
          <small>{t("MCP 调用成功率")}</small>
          <strong>{tools ? percent(tools.rate) : "—"}</strong>
          <small>
            {tools
              ? t(
                  "最近 200 条结果中识别 {0} 次，失败 {1} 次",
                  tools.total.toLocaleString(language),
                  tools.failed,
                )
              : health === null
                ? t("工具结果读取失败，请刷新重试。")
                : t("没有可识别的 MCP 执行记录。")}
          </small>
        </Card>
      </div>
      <CostDiagnostic key={days} days={days} />
      {me?.permissions.includes("write:agents") && !me.impersonator && <Quality key={me.key_id} />}
    </>
  );
}

function UsageCards({days}: {days: number}) {
  const {t, language} = usePreferences();
  const [data, load] = useState<UsageOverview | null>();
  useEffect(() => {
    let live = true;
    async function fetchUsage() {
      try {
        const result = await api.usageOverview(days);
        if (live) load(result);
      } catch {
        if (live) load(null);
      }
    }
    void fetchUsage();
    return () => {
      live = false;
    };
  }, [days]);
  if (!data)
    return data === null ? (
      <Card size="small">
        <small>{t("用量读取失败，请刷新重试。")}</small>
      </Card>
    ) : (
      [0, 1, 2].map((key) => <Card key={key} size="small" loading />)
    );
  const {rate, tokens, cost} = usageTotals(data);
  const metrics = [
    [t("窗口内运行成功率"), percent(rate), t("成功 {0} 次，失败 {1} 次", data.succeeded, data.failed)],
    [
      t("窗口内上报 Token"),
      tokens?.toLocaleString(language) ?? "—",
      t("已上报 {0} / {1} 次", data.runs_with_usage, data.runs),
    ],
    [
      t("已定价模型成本"),
      cost === null ? "—" : `${cost.toLocaleString(language, {maximumFractionDigits: 6})} ${data.currency}`,
      t("上报运行中已定价 {0} / {1} 次", data.runs_with_cost, data.runs_with_usage),
    ],
  ];
  return (
    <>
      {metrics.map(([title, value, detail]) => (
        <Card size="small" key={title}>
          <small>{title}</small>
          <strong>{value}</strong>
          <small>{detail}</small>
        </Card>
      ))}
    </>
  );
}

function Quality() {
  const {t, language} = usePreferences();
  const agents = useWorkspace((s) => s.agents);
  const [data, load] = useState<{jobs: Job[]; suites: Summary[]} | null>();
  const [selected, choose] = useState("");
  useEffect(() => {
    let live = true;
    void Promise.all([request<Job[]>("/evaluations/jobs"), request<Summary[]>("/evaluations/suites")])
      .then(([jobs, suites]) => {
        if (live)
          load({
            jobs: jobs
              .filter((j) => !j.schedule)
              .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at)),
            suites,
          });
      })
      .catch(() => {
        if (live) load(null);
      });
    return () => {
      live = false;
    };
  }, []);
  if (!data) {
    if (data === null) return <small>{t("评测概览暂不可用。")}</small>;
    return (
      <p role="status" className="obs-loading">
        <Spin size="small" />
        {t("正在加载评测概览…")}
      </p>
    );
  }
  if (!data.jobs.length) return <small>{t("最近没有评测批次。")}</small>;
  const targets = data.jobs.filter(
    (job, i, all) => all.findIndex((x) => x.suite_id === job.suite_id && x.agent_id === job.agent_id) === i,
  );
  const target = targets.find((j) => j.id === selected) ?? targets[0];
  const suite = data.suites.find((s) => s.id === target.suite_id);
  const series = suite ? evaluationSeries(data.jobs, target, suite.count) : [];
  return (
    <>
      <div className="obs-head">
        <strong>{t("评测与告警 · 最近 30 个批次中的目标")}</strong>
        <Select
          style={{width: 350, maxWidth: "100%"}}
          aria-label={t("评测与告警目标")}
          value={target.id}
          onChange={(v) => choose(String(v))}
          options={targets.map((j) => ({
            value: j.id,
            label: [
              data.suites.find((s) => s.id === j.suite_id)?.name,
              j.suite_id.slice(0, 8),
              agents.find((a) => a.id === j.agent_id)?.name,
              j.agent_id.slice(0, 8),
            ]
              .filter(Boolean)
              .join(" · "),
          }))}
        />
      </div>
      <div className="obs-pair">
        <Card size="small" title={t("完整批次通过率 · 最新在前")}>
          {series.length >= 2 && <QualityDiagnostic current={series[0]} previous={series[1]} />}
          {!suite ? (
            <small>{t("缺少套件用例总数，无法计算通过率。")}</small>
          ) : !series.length ? (
            <small>{t("最近 30 个批次中没有匹配的完整报告。")}</small>
          ) : (
            series.map((j) => (
              <div className="obs-day" key={j.id}>
                <span>
                  {new Date(j.created_at).toLocaleString(language, {
                    month: "numeric",
                    day: "numeric",
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </span>
                <Progress percent={j.rate ?? 0} showInfo={false} />
                <b>{percent(j.rate)}</b>
                <small>
                  {t("通过 {0} / {1} · 门槛 {2}%", j.passed, suite.count, j.threshold ?? "—")} ·{" "}
                  {j.id.slice(0, 8)}
                </small>
              </div>
            ))
          )}
        </Card>
        <AlertSummary key={target.id} target={target} />
      </div>
    </>
  );
}

type Alerts = {
  enabled: boolean;
  threshold: number;
  muted_until: string | null;
  events: {delivery: string; created_at: string}[];
};
function AlertSummary({target}: {target: Job}) {
  const {t, language} = usePreferences();
  const [data, load] = useState<Alerts | null>();
  const path = `/evaluations/alerts/${encodeURIComponent(target.suite_id)}/${encodeURIComponent(target.agent_id)}`;
  useEffect(() => {
    let live = true;
    void request<Alerts>(path)
      .then((result) => {
        if (live) load(result);
      })
      .catch(() => {
        if (live) load(null);
      });
    return () => {
      live = false;
    };
  }, [path]);
  return (
    <Card size="small" title={t("最近告警（最多 30 条）")}>
      {!data ? (
        data === null ? (
          <small>{t("告警记录暂不可用，请检查访问权限。")}</small>
        ) : (
          <p role="status" className="obs-loading">
            <Spin size="small" />
            {t("正在加载告警…")}
          </p>
        )
      ) : (
        <>
          <Tag color={data.enabled ? "blue" : "default"}>
            {data.enabled ? t("低于 {0}% 或执行异常", data.threshold) : t("告警已关闭")}
          </Tag>
          {data.muted_until && (
            <small>{t("静默至 {0}", new Date(data.muted_until).toLocaleString(language))}</small>
          )}
          <div className="obs-head">
            <span>{t("告警记录数")}</span>
            <strong>{data.events.length}</strong>
          </div>
          {[
            ["muted", t("已静默")],
            ["failed", t("投递失败")],
            ["sent", t("已投递")],
          ].map(([key, label]) => (
            <div className="obs-head" key={key}>
              <span>{label}</span>
              <strong>{data.events.filter((e) => e.delivery === key).length}</strong>
            </div>
          ))}
          {data.events.length > 0 && (
            <small>
              {t("最近一次告警 {0}", new Date(data.events[0].created_at).toLocaleString(language))}
            </small>
          )}
        </>
      )}
    </Card>
  );
}
