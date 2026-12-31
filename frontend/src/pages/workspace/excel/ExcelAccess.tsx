import {useEffect, useState, useCallback, useRef} from "react";
import {Alert, Button, Modal, Text, Inline} from "@prism/ui";
import {api, request} from "../../../api";
import {isTauri} from "../../../desktop/runtime";
import {useAuth} from "../../../stores/auth";
import {useWorkspace} from "../../../stores/workspace";
import {useUi} from "../../../stores/ui";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent, AgentCapabilityReadiness} from "../../../types";

export const excelGroups = [
  [
    "excel.create",
    "excel.sheets",
    "excel.read",
    "excel.write",
    "excel.add_sheet",
    "excel.summary",
    "send_file_to_user",
  ],
  ["excel.chart", "excel.dashboard", "excel.pivot", "excel.groupby", "excel.conditional_format"],
  [
    "excel.style",
    "excel.freeze",
    "excel.filter",
    "excel.validation",
    "excel.print",
    "excel.protect",
    "excel.hide",
  ],
  ["excel.profile", "excel.clean", "excel.deduplicate", "excel.sort", "excel.transpose"],
  ["excel.lookup", "excel.join", "excel.stack", "excel.split", "excel.csv", "excel.compare"],
  [
    "excel.formulas",
    "excel.formula_errors",
    "excel.external_links",
    "excel.named_ranges",
    "excel.merged_ranges",
  ],
  ["agent_list", "spawn_subagent", "spawn_subagents"],
];
const excelNames = excelGroups.flat().filter((name) => name.startsWith("excel."));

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
  const me = useAuth((s) => s.me);
  const manage = me?.permissions.includes("write:agents") && me.permissions.includes("write:policy");
  const handle = useUi((s) => s.handle);
  const [result, setResult] = useState<{report: AgentCapabilityReadiness; directory: boolean} | null>();
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<number[]>([]);
  const serial = useRef(0);
  const [attempt, setAttempt] = useState<string[]>([]);
  const id = agent.id;
  const access = agent.local_directory_access;
  const disabled = agent.tool_scope === "none";
  const labels = [
    t("基础制表与交付"),
    t("图表与透视汇总"),
    t("格式、筛选与保护"),
    t("清洗与排序"),
    t("关联、拆分与导出"),
    t("公式与引用检查"),
    t("多专家协作（可委派其他智能体）"),
  ];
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
  const missing = (name: string) => !available.has(name) && !report.unavailable_tools.includes(name);
  const wanted = chosen.flatMap((i) => excelGroups[i]).filter(missing);
  const count = excelNames.filter((name) => available.has(name)).length;
  const blocked = attempt.filter((name) => !available.has(name));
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
  async function authorizeDirectory() {
    setBusy(true);
    try {
      const {invoke} = await import("@tauri-apps/api/core");
      const path = await invoke<string | null>("choose_agent_work_directory", {agentId: id});
      if (!path) return;
      const saved = await api.updateAgent(id, {
        local_directory_access: "edit",
        refresh_local_directory_grant: true,
      });
      useWorkspace.getState().upsert(saved);
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
      retry();
    }
  }
  async function grant() {
    if (!manage || disabled || !directory || busy || !wanted.length) return;
    setBusy(true);
    try {
      await api.changeToolAccess(id, wanted, "allow");
      setAttempt(wanted);
      setOpen(false);
      const saved = await api.agent(id);
      useWorkspace.getState().upsert(saved);
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
      retry();
    }
  }
  return (
    <div style={{display: "grid", gap: 8}}>
      {ready ? (
        <Text type="secondary">{t("可用工具：{0}", gaps.length ? "office.exec" : required.join(", "))}</Text>
      ) : (
        <Alert
          type="warning"
          message={
            disabled
              ? t("此专家已禁用工具，请先在智能体配置中启用。")
              : !directory
                ? t("请检查 Excel 工作目录权限")
                : t("请检查 Excel 制表工具授权")
          }
          description={t(
            "{0}。office.exec：{1}。",
            gaps.map((name) => t("{0}（{1}）", name, reason(name))).join(" · "),
            reason("office.exec"),
          )}
        />
      )}
      {blocked.length > 0 && <Text>{t("复检后仍不可用：{0}", blocked.join(", "))}</Text>}
      <Inline wrap>
        <Text type="secondary">{t("Excel 工具可用 {0}/{1}", count, excelNames.length)}</Text>
        {!directory && manage && !disabled && isTauri() && (
          <Button size="small" disabled={busy} onClick={() => void authorizeDirectory()}>
            {t("选择目录并授予编辑权限")}
          </Button>
        )}
        <Button
          size="small"
          disabled={busy}
          onClick={() => {
            setChosen([]);
            setOpen(true);
          }}
        >
          {t("管理 Excel 工具")}
        </Button>
        <Button size="small" disabled={busy} onClick={retry}>
          {t("重新检查")}
        </Button>
      </Inline>
      {!ready && !disabled && !manage && <small>{t("请联系有智能体和策略管理权限的管理员。")}</small>}
      {!ready && !disabled && manage && !directory && !isTauri() && (
        <small>{t("请在桌面端重新授权工作目录。")}</small>
      )}
      {open && (
        <Modal open title={t("管理 Excel 工具")} footer={null} onCancel={() => setOpen(false)}>
          <div style={{display: "grid", gap: 12}}>
            <p>{t("选择需要补齐的工具组。确认后仅为当前专家绑定并申请授权，原有工具和审批要求保留。")}</p>
            {excelGroups.map((names, i) => (
              <div key={names[0]}>
                <Button
                  size="small"
                  type={chosen.includes(i) ? "primary" : "default"}
                  aria-pressed={chosen.includes(i)}
                  disabled={busy || !manage || !directory || disabled || !names.some(missing)}
                  onClick={() =>
                    setChosen(chosen.includes(i) ? chosen.filter((x) => x !== i) : [...chosen, i])
                  }
                >
                  {labels[i]} · {names.filter((n) => available.has(n)).length}/{names.length}
                </Button>
                <div style={{fontSize: 12, marginTop: 6, overflowWrap: "anywhere"}}>
                  {names.map((name) => t("{0}（{1}）", name, reason(name))).join(" · ")}
                </div>
              </div>
            ))}
            {!directory && <Text>{t("请先在桌面端选择并授权可编辑目录，再补齐工具。")}</Text>}
            {!!wanted.length && <Text>{t("本次申请：{0}", wanted.join(", "))}</Text>}
            <Inline wrap>
              <Button onClick={() => setOpen(false)} disabled={busy}>
                {t("取消")}
              </Button>
              <Button type="primary" disabled={!wanted.length || busy} onClick={() => void grant()}>
                {t("确认绑定并授权 {0} 项", wanted.length)}
              </Button>
            </Inline>
          </div>
        </Modal>
      )}
    </div>
  );
}
