import {lazy, Suspense, useState, useMemo, useEffect} from "react";
import {Button, Select, Input} from "@prism/ui";
import {usePreferences} from "../../../preferences/Preferences";
import {saveResultBlob} from "../../../api";
import {useGridJob} from "./gridJobs";
import {columnLabel} from "./sheetCoordinates";
import type {Engine} from "./gridEngine";
import type {Matrix} from "./gridAnalysis";
import {crossTable, pinSelection, readSource, repairFormula, type Source} from "./gridMetrics";
const Chart = lazy(() => import("./GridChart"));
type Props = {engine: Engine; revision?: number; apply: (rows: Matrix) => void};
const defaults = {row: 0, column: -1, value: 1, filter: 0, match: "", operation: "sum"};
export function GridInsights({engine, revision, apply}: Props) {
  const {t} = usePreferences();
  const {execute, cancel, pending} = useGridJob();
  const [saving, setSaving] = useState(false);
  const [source, pin] = useState<Source>();
  const [diagnose, setMode] = useState(false);
  const [data, load] = useState<ReturnType<typeof readSource>>();
  const [problem, warn] = useState("");
  const [config, configure] = useState(defaults);
  const [offset, page] = useState(0);
  function start(scan: boolean) {
    try {
      const next = pinSelection(engine.book);
      setMode(scan);
      pin(next);
      page(0);
      configure(defaults);
      load(undefined);
      warn("");
    } catch {
      warn(t("请缩小范围至 5 万格以内。"));
    }
  }
  useEffect(() => {
    if (!source || revision === undefined) return;
    try {
      const next = readSource(engine.book, source, diagnose);
      load(next);
      if (next.rows[0]?.length === 1) configure((prev) => ({...prev, value: 0}));
    } catch {
      load(undefined);
      warn(t("工作表或单元格已变化，请重新读取选区。"));
    }
  }, [source, engine, revision, diagnose, t]);
  const summary = useMemo(() => {
    if (!data || diagnose || !data.rows[0]?.length) return;
    try {
      return crossTable(data.rows, config, t("汇总结果"));
    } catch {
      return;
    }
  }, [data, config, diagnose, t]);
  const fields = (data?.rows[0] ?? []).map((v, i) => ({
    value: i,
    label: `${columnLabel(i)} · ${String(v ?? "")}`,
  }));
  const metrics = {sum: t("求和"), avg: t("平均值"), count: t("计数"), min: t("最小值"), max: t("最大值")};
  return (
    <>
      <div className="xs-actions">
        <Button onClick={() => start(false)}>{t("透视与看板")}</Button>
        <Button onClick={() => start(true)}>{t("公式诊断")}</Button>
      </div>
      {problem && <small role="alert">{problem}</small>}
      {source && (
        <>
          <div className="xs-actions">
            <strong>
              {source.name} · {source.address}
            </strong>
            <Button
              onClick={() => {
                pin(undefined);
                load(undefined);
                warn("");
              }}
            >
              {t("关闭")}
            </Button>
          </div>
          {diagnose && data && (
            <>
              <small>{t("发现 {0} 个公式问题", data.issues.length)}</small>
              {data.issues.slice(offset, offset + 10).map((issue) => (
                <div key={issue.address}>
                  <strong>
                    {issue.address} · {issue.error}
                  </strong>
                  <pre>{issue.formula}</pre>
                  {issue.repair && (
                    <>
                      <pre>→ {issue.repair}</pre>
                      <Button
                        onClick={() => {
                          try {
                            repairFormula(engine.book, source, issue);
                            load(readSource(engine.book, source, true));
                            warn("");
                            page(0);
                          } catch {
                            warn(t("工作表或单元格已变化，请重新读取选区。"));
                          }
                        }}
                      >
                        {t("确认修复公式")}
                      </Button>
                    </>
                  )}
                </div>
              ))}
              <div className="xs-actions">
                {offset > 0 && <Button onClick={() => page(offset - 10)}>{t("上一页")}</Button>}
                {data.issues.length > offset + 10 && (
                  <Button onClick={() => page(offset + 10)}>{t("下一页")}</Button>
                )}
              </div>
            </>
          )}
          {!diagnose && data && (
            <>
              <small>{t("首行作为字段名。固定区域随快照刷新，扩大范围后请重新选择。")}</small>
              {(["row", "column", "value", "filter"] as const).map((key, i) => (
                <div key={key}>
                  <small>{[t("行字段"), t("列字段"), t("值字段"), t("筛选字段")][i]}</small>
                  <Select
                    style={{width: "100%"}}
                    value={config[key]}
                    options={key === "column" ? [{value: -1, label: t("不分列")}, ...fields] : fields}
                    onChange={(v) => configure({...config, [key]: Number(v)})}
                  />
                </div>
              ))}
              <Input
                placeholder={t("输入筛选关键词")}
                value={config.match}
                onChange={(e) => configure({...config, match: e.target.value})}
              />
              <Select
                options={Object.entries(metrics).map(([value, label]) => ({value, label}))}
                value={config.operation}
                onChange={(operation) => configure({...config, operation})}
              />
              {!summary ? (
                t("透视结果过大，请筛选数据或减少分组。")
              ) : (
                <>
                  <strong>
                    {t(
                      "有效记录 {0} · 分组 {1} · 结果 {2}",
                      summary.count,
                      summary.chart.length - 1,
                      summary.total?.toLocaleString() ?? "—",
                    )}
                  </strong>
                  <pre>
                    {summary.table
                      .slice(0, 21)
                      .map((row) => row.join("\t"))
                      .join("\n")}
                  </pre>
                  <Button
                    disabled={!summary.count}
                    onClick={() => {
                      try {
                        apply(summary.table);
                      } catch {
                        warn(t("操作失败，请检查选区、列号、唯一键、数值及权限。"));
                      }
                    }}
                  >
                    {t("确认写入新表（仅值）")}
                  </Button>
                  <small>
                    {t("独立文件仅包含参与汇总的明细（全部字段，仅值）和可刷新的 Excel 透视表。")}
                  </small>
                  <Button
                    disabled={!summary.count || saving || config.row === config.column}
                    onClick={async () => {
                      setSaving(true);
                      warn("");
                      try {
                        const copy = await execute({
                          kind: "pivot",
                          headers: data.rows[0],
                          records: summary.records,
                          table: summary.table,
                          row: config.row,
                          column: config.column,
                          value: config.value,
                          operation: config.operation,
                          caption: metrics[config.operation as keyof typeof metrics],
                          dataSheet: t("透视明细"),
                          pivotSheet: t("数据透视表"),
                        });
                        await saveResultBlob(copy, copy.name);
                      } catch (error) {
                        if (!(error instanceof DOMException && error.name === "AbortError"))
                          warn(t("透视表导出失败，请检查字段和数据。"));
                      } finally {
                        setSaving(false);
                      }
                    }}
                  >
                    {saving ? t("处理中") : t("导出原生 Excel 透视表")}
                  </Button>
                  {pending && <Button onClick={cancel}>{t("取消")}</Button>}
                  {config.row === config.column && <small>{t("请为行和列选择不同字段。")}</small>}
                  {summary.count > 0 &&
                    summary.chart.length <= 1001 &&
                    ["sum", "count"].includes(config.operation) && (
                      <Suspense fallback={null}>
                        <Chart rows={summary.chart} />
                      </Suspense>
                    )}
                </>
              )}
            </>
          )}
        </>
      )}
    </>
  );
}
