import {Button, Select, Tag} from "@prism/ui";
import type {Suite} from "./evalLibrary";
import {RegressionAlerts} from "./RegressionAlerts";
import {regressionDraft} from "./regressionDraft";
import {useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {type Batch, batchChanges, batchTrend} from "./evalTrends";

export function EvaluationTrends({
  jobs,
  suite,
  agent,
  preview,
  onDraft,
}: {
  jobs: Batch[];
  suite: string;
  agent: string;
  preview: Suite;
  onDraft?: (json: string) => void;
}) {
  const {t, language} = usePreferences();
  const [baseline, setBaseline] = useState("");
  const names = preview.cases.map((c) => c.name);
  const reports = batchTrend(jobs, suite, agent, names);
  const [latest, ...history] = reports;
  if (!latest)
    return (
      <section className="eval-stack">
        <RegressionAlerts reports={reports} />
        <small>{t("最近 30 个批次中没有匹配的完整报告。")}</small>
      </section>
    );
  const base = history.find((j) => j.id === baseline) ?? history[0];
  const changes = base ? batchChanges(latest, base) : [];
  const regressions = changes.filter((c) => !c.previous.failures.length).length;
  const restored = changes.filter((c) => !c.current.failures.length).length;
  const percentage = (n: number) => Number(((100 * n) / names.length).toFixed(1));
  const label = (j: Batch) =>
    new Date(j.created_at).toLocaleString(language) +
    " · " +
    j.id.slice(0, 8) +
    " · " +
    Array.from(new Set(j.results.map((r) => r.model || t("模型未知")))).join(", ");
  const reasons: Record<string, string> = {
    contains: t("缺少预期文本"),
    not_contains: t("出现禁止文本"),
    min_tool_calls: t("工具调用不足"),
    max_tool_calls: t("工具调用过多"),
    max_duration_ms: t("耗时超限"),
  };
  const describe = (codes: string[]) =>
    codes.map((code) => reasons[code] ?? code).join(", ") || t("断言通过");
  return (
    <section className="eval-stack" style={{overflowWrap: "anywhere"}}>
      <RegressionAlerts reports={reports} />
      <strong>{t("完整批次通过率 · 最新在前")}</strong>
      <div style={{maxHeight: 210, overflowY: "auto"}}>
        {[latest, ...history].map((j) => (
          <div key={j.id} style={{paddingBlock: 5}}>
            <b>
              {percentage(j.passed)}% ({j.passed}/{names.length})
            </b>{" "}
            · {label(j)}
            <div style={{height: 5, background: "rgba(128,128,128,.16)"}}>
              <div style={{height: "100%", background: "#159776", width: percentage(j.passed) + "%"}} />
            </div>
          </div>
        ))}
      </div>
      {(latest.passed < names.length || (base && base.passed < names.length)) && (
        <>
          <div className="eval-actions">
            {latest.passed < names.length && (
              <Button disabled={!onDraft} onClick={() => onDraft?.(regressionDraft(preview, latest))}>
                {t("用最新失败项生成草稿")}
              </Button>
            )}
            {base && base.passed < names.length && (
              <Button disabled={!onDraft} onClick={() => onDraft?.(regressionDraft(preview, base))}>
                {t("用基线失败项生成草稿")}
              </Button>
            )}
          </div>
          <small>
            {onDraft
              ? t("草稿包含原始输入和断言，请核对后保存到本机。")
              : t("请先结束本机评测并保存或取消当前编辑。")}
          </small>
        </>
      )}
      {base && (
        <>
          <span>{t("对比基线")}</span>
          <Select
            aria-label={t("对比基线")}
            value={baseline === base.id ? baseline : ""}
            options={[
              {value: "", label: t("自动使用上一次完整批次")},
              ...history.map((j) => ({value: j.id, label: label(j)})),
            ]}
            onChange={(v) => setBaseline(String(v))}
          />
          <small>
            {label(base)} → {label(latest)}
          </small>
          <strong>{t("通过率变化 {0} 个百分点", percentage(latest.passed - base.passed))}</strong>
          {base.passed < names.length && (
            <strong>{t("基线失败项已恢复 {0} / {1}", restored, names.length - base.passed)}</strong>
          )}
          {regressions > 0 && (
            <div role="alert">
              <Tag color="red">{t("新增失败 {0} 项", regressions)}</Tag>
            </div>
          )}
          {changes.map(({current, previous}) => (
            <div key={current.name}>
              <Tag color={!current.failures.length ? "green" : !previous.failures.length ? "red" : "blue"}>
                {!current.failures.length
                  ? t("已恢复")
                  : !previous.failures.length
                    ? t("新增失败")
                    : t("持续失败")}
              </Tag>{" "}
              {current.name} · {describe(previous.failures)} → {describe(current.failures)}
              {previous.ms != null && current.ms != null && (
                <small>
                  {" "}
                  · {previous.ms} ms → {current.ms} ms
                </small>
              )}
            </div>
          ))}
        </>
      )}
    </section>
  );
}
