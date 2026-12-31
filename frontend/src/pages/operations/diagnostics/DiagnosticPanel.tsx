import {Button, Card, Disclosure, DisclosureSummary, Spin, Tag} from "@prism/ui";
import {useEffect, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {Run, RunEvent, UsageBucket} from "../../../types";
import {costSignal, repeatedTools, unusualRuns} from "./diagnosticRules";
import {type Batch, batchChanges} from "../evaluations/evalTrends";
import {ReviewButton} from "./DiagnosisJournal";

export function CostDiagnostic({days}: {days: number}) {
  const {t, language} = usePreferences();
  const [rows, setRows] = useState<UsageBucket[] | null>();
  useEffect(() => {
    let live = true;
    async function read() {
      try {
        const data = await api.usageTimeline(days, "day");
        if (live) setRows(data);
      } catch {
        if (live) setRows(null);
      }
    }
    void read();
    return () => {
      live = false;
    };
  }, [days]);
  if (rows === undefined)
    return (
      <p role="status" className="obs-loading">
        <Spin size="small" />
        {t("正在加载…")}
      </p>
    );
  if (!rows) return <small>{t("成本趋势读取失败，暂不能比较。")}</small>;
  const signal = costSignal(rows);
  if (!signal)
    return <small>{t("成本诊断需要最近一个完整 UTC 日和至少三个历史日，每天至少三次已定价运行。")}</small>;
  const {day, average, baseline, high} = signal;
  const money = (n: number) => n.toLocaleString(language, {maximumSignificantDigits: 5});
  return (
    <div style={{overflowWrap: "anywhere"}}>
      {high && <Tag color="red">{t("单次成本上升")}</Tag>}{" "}
      <small>
        {t(
          "{0} UTC · 单次均价 {1} {2} · 前 {3} 个有效日的中位数 {4} {2}",
          day.key,
          money(average),
          day.currency,
          signal.days,
          money(baseline),
        )}{" "}
        · {t("已定价 {0} / {1} 次运行", day.runs_with_cost, day.runs)}
      </small>
      {high && <p>{t("单次均价至少翻倍。请核对模型组合、定价覆盖和长输入。")}</p>}
      {high && (
        <ReviewButton signal={{kind: "cost", source: day.key, before: average, currency: day.currency}} />
      )}
    </div>
  );
}

export function QualityDiagnostic({current, previous}: {current: Batch; previous: Batch}) {
  const {t} = usePreferences();
  const changed = batchChanges(current, previous).filter((c) => !c.previous.failures.length);
  if (!changed.length) return null;
  return (
    <Disclosure>
      <DisclosureSummary>
        <Tag color="red">{t("新增失败 {0} 项", changed.length)}</Tag>
        {t("查看退化用例")}
      </DisclosureSummary>
      <div style={{overflowWrap: "anywhere"}}>
        <small>
          {previous.id} → {current.id}
        </small>
        {changed.map(({current: c, previous: p}) => (
          <p key={c.name}>
            {c.name} · {p.model || t("模型未知")} → {c.model || t("模型未知")} · {c.failures.join(", ")}
          </p>
        ))}
        <small>{t("请在评测中心复测并核对断言。模型标识变化不能单独证明退化原因。")}</small>
        <ReviewButton
          signal={{
            kind: "quality",
            source: current.id,
            before: changed.length,
            agent: current.agent_id,
            suite: current.suite_id,
            count: current.results.length,
            indices: changed.map((c) => current.results.indexOf(c.current)),
          }}
        />
      </div>
    </Disclosure>
  );
}

export function RunDiagnostics({
  runs,
  events,
  open,
}: {
  runs: Run[];
  events?: RunEvent[];
  open: (run: Run) => void;
}) {
  const {t, language} = usePreferences();
  const fmt = (n: number) => n.toLocaleString(language);
  const findings = [
    ...unusualRuns(runs, "duration")
      .slice(0, 3)
      .map((f) => ({
        run: f.run,
        title: t("运行耗时偏高"),
        signal: {
          kind: "duration" as const,
          source: f.run.id,
          before: f.value,
          agent: f.run.agent_id ?? "",
          model: f.run.model ?? "",
        },
        detail: t("{0} ms，同组其他 {1} 次运行中位数 {2} ms", fmt(f.value), f.count, fmt(f.baseline)),
        hint: t("展开轨迹，检查模型等待、工具耗时与审批停留。"),
      })),
    ...unusualRuns(runs, "input")
      .slice(0, 3)
      .map((f) => ({
        run: f.run,
        title: t("输入 Token 偏高"),
        signal: {
          kind: "input" as const,
          source: f.run.id,
          before: f.value,
          agent: f.run.agent_id ?? "",
          model: f.run.model ?? "",
        },
        detail: t("{0} Token，同组其他 {1} 次运行中位数 {2} Token", fmt(f.value), f.count, fmt(f.baseline)),
        hint: t("核对召回片段与会话历史，确认是否存在重复上下文。"),
      })),
    ...repeatedTools(runs, events ?? [])
      .slice(0, 3)
      .map((f) => ({
        run: f.run,
        title: t("工具重复失败"),
        signal: {
          kind: "tool" as const,
          source: f.run.id,
          before: (f.failed * 100) / f.seq.size,
          agent: f.run.agent_id ?? "",
          model: f.run.model ?? "",
          service: f.service,
          tool: f.name,
        },
        detail: t("{0} 调用 {1} 次，失败 {2} 次", f.tool, f.seq.size, f.failed),
        hint: t("核对参数、错误码和重试策略。多次调用可能属于不同步骤。"),
      })),
  ];
  return (
    <Card size="small" title={t("智能诊断 · 规则分析")}>
      <small>
        {t(
          "同 Agent 和模型至少四个其他成功样本。耗时或输入达到中位数三倍且至少 10 秒或 4000 Token。每类最多展示三条。",
        )}
      </small>
      {events && (
        <div>
          <small>{t("工具诊断仅含当前样本中至少调用三次、失败两次的工具。")}</small>
        </div>
      )}
      {!findings.length && <p>{t("当前可比较数据未触发运行诊断规则。")}</p>}
      {findings.map((f) => (
        <div
          key={JSON.stringify([f.run.id, f.title, f.detail])}
          style={{overflowWrap: "anywhere", marginTop: 12}}
        >
          <div className="obs-head">
            <span>
              <Tag color="blue">{f.title}</Tag> {f.detail}
            </span>
            <Button size="small" onClick={() => open(f.run)}>
              {t("查看轨迹 {0}", f.run.id.slice(-12))}
            </Button>
          </div>
          <small>{f.hint}</small>
          <ReviewButton signal={f.signal} />
        </div>
      ))}
    </Card>
  );
}
