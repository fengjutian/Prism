import {Select, Tag} from "@prism/ui";
import {useState} from "react";
import {usePreferences} from "../../preferences/Preferences";
import {type Batch, batchChanges, batchTrend} from "./evalTrends";

export function EvaluationTrends({
  jobs,
  suite,
  agent,
  names,
}: {
  jobs: Batch[];
  suite: string;
  agent: string;
  names: string[];
}) {
  const {t, language} = usePreferences();
  const [baseline, setBaseline] = useState("");
  const [latest, ...history] = batchTrend(jobs, suite, agent, names);
  if (!latest) return <small>{t("最近 30 个批次中没有匹配的完整报告。")}</small>;
  const base = history.find((j) => j.id === baseline) ?? history[0];
  const changes = base ? batchChanges(latest, base) : [];
  const regressions = changes.filter((c) => !c.previous.failures.length).length;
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
            </div>
          ))}
        </>
      )}
    </section>
  );
}
