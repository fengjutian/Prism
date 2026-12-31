import {useEffect, useState, useCallback, useRef} from "react";
import {Alert, Button, Text, Inline} from "@prism/ui";
import {api, request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent, AgentCapabilityReadiness} from "../../../types";

const requirements: Record<string, string[]> = {
  sales: ["excel.create", "excel.chart"],
  budget: ["excel.create", "excel.conditional_format"],
  stock: ["excel.create", "excel.conditional_format"],
  pivot: ["excel.create", "excel.pivot"],
  chart: ["excel.create", "excel.chart"],
  clean: ["excel.profile", "excel.clean", "excel.deduplicate"],
  join: ["excel.join", "excel.lookup"],
  audit: ["excel.formulas", "excel.formula_errors", "excel.external_links"],
};
export function ExcelAccess({agent, task}: {agent: Agent; task?: string}) {
  const {t} = usePreferences();
  const [result, setResult] = useState<{report: AgentCapabilityReadiness; directory: boolean} | null>();
  const serial = useRef(0);
  const id = agent.id;
  const access = agent.local_directory_access;
  const disabled = agent.tool_scope === "none";
  const retry = useCallback(() => {
    const ticket = ++serial.current;
    setResult(undefined);
    void Promise.all([
      api.agentCapabilityReadiness(id),
      access === "edit"
        ? request<boolean>(`/agents/${encodeURIComponent(id)}/directory-grant`)
        : Promise.resolve(false),
    ]).then(
      ([report, directory]) => {
        if (ticket === serial.current) setResult({report, directory});
      },
      () => {
        if (ticket === serial.current) setResult(null);
      },
    );
  }, [id, access]);
  useEffect(() => {
    retry();
    return () => {
      serial.current++;
    };
  }, [retry]);
  if (result === undefined) return <Text type="secondary">{t("正在检查任务所需工具…")}</Text>;
  if (!result)
    return (
      <Inline>
        <Text>{t("能力检查失败，发送时会重新校验。")}</Text>
        <Button size="small" onClick={retry}>
          {t("重新检查")}
        </Button>
      </Inline>
    );
  const {report} = result;
  const directory = result.directory && access === "edit";
  const available = new Set(report.available_tools);
  const required = (task && requirements[task]) || ["excel.create"];
  const gaps = required.filter((name) => !available.has(name));
  const ready = !gaps.length || available.has("office.exec");
  function reason(name: string) {
    const code = report.tool_issues?.[name];
    if (available.has(name)) return report.approval_tools?.includes(name) ? t("需审批") : t("可用");
    if (code === "tool_not_found") return t("未注册");
    if (code === "tool_disabled") return t("已停用");
    if (code === "dependency_missing") return t("缺少运行依赖");
    if (agent.tool_scope === "allowlist" && !agent.tool_names?.includes(name)) return t("未绑定");
    if (name.startsWith("excel.") && !directory) return t("缺少有效的目录编辑授权");
    if (report.denied_tools.includes(name)) return t("策略未放行");
    return t("不可用");
  }
  if (ready) return null;
  return (
    <Alert
      type="warning"
      message={
        disabled
          ? t("?????????????????????")
          : !directory
            ? t("?????????? Excel ??????????")
            : t("?????????? Excel ???????")
      }
      description={t(
        "{0}?office.exec?{1}?",
        gaps.map((name) => t("{0}?{1}?", name, reason(name))).join(" ? "),
        reason("office.exec"),
      )}
    />
  );
}
