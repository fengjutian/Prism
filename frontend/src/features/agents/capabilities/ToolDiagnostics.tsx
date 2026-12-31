import {useState} from "react";
import {Button, Input, Select, Inline, FormItem, Text, Popconfirm, downloadText} from "@prism/ui";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent, AgentTool} from "../../../types";
import type {CapabilityPatch} from "./AgentCapabilities";
import {diagnose, getPlan, type PlanInput, type ToolPlan} from "./toolPlan";

export function ToolDiagnostics({
  agent,
  tools,
  initial,
  input,
  draft,
  apply,
  reload,
  onError,
  disabled,
}: {
  agent: Agent;
  tools: AgentTool[];
  initial: ToolPlan;
  input: PlanInput;
  draft: CapabilityPatch;
  apply: (p: CapabilityPatch) => void;
  reload: (grants: string[]) => Promise<void>;
  onError: (e: unknown) => void;
  disabled: boolean;
}) {
  const {t} = usePreferences();
  const [plan, setPlan] = useState(initial);
  const [params, setParams] = useState(input);
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [issues, setIssues] = useState(true);
  const [selection, select] = useState<string[]>([]);
  const rows = diagnose(agent, tools, plan.next);
  const visible = rows.filter(
    (r) => (!issues || !r.available) && r.name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const chosen = rows.filter((r) => selection.includes(r.name));
  const grants = chosen.filter((r) => r.grantable).map((r) => r.name);
  const fixes = chosen.filter((r) => r.bindable).map((r) => r.name);
  const count = (key: "bound" | "allowed" | "available" | "approval") =>
    String(rows.filter((r) => r[key]).length);
  const locked = disabled || busy;
  const allowlist = (draft.tool_scope ?? agent.tool_scope) === "allowlist";
  const pending = !!draft.tool_sync;
  const manual = draft.tool_names !== undefined && !pending;
  const pinned = plan.record.mode === "pinned";
  async function preview(next: PlanInput) {
    setBusy(true);
    try {
      const result = await getPlan(agent.id, next);
      setPlan(result);
      setParams(next);
      select([]);
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }
  async function grant() {
    setBusy(true);
    try {
      await api.changeToolAccess(agent.id, grants, "allow");
      await reload(grants);
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Text strong>
        {t(
          "当前绑定和候选工具 · 共 {0} 项 · 已绑定 {1} · 已授权 {2} · 可用 {3} · 需审批 {4}",
          String(rows.length),
          count("bound"),
          count("allowed"),
          count("available"),
          count("approval"),
        )}
      </Text>
      <Inline wrap>
        <Input placeholder={t("搜索工具名称")} value={query} onChange={(e) => setQuery(e.target.value)} />
        <Button size="small" onClick={() => setIssues(!issues)}>
          {issues ? t("显示所有工具") : t("只看异常")}
        </Button>
        <Button
          size="small"
          onClick={() =>
            downloadText(
              JSON.stringify(
                {agent_id: agent.id, rows, version: plan.version, added: plan.added, removed: plan.removed},
                null,
                2,
              ),
              "agent-diagnostics.json",
              "application/json",
            )
          }
        >
          {t("导出诊断报告")}
        </Button>
      </Inline>
      <div style={{maxHeight: 200, overflow: "auto", overflowWrap: "anywhere"}}>
        {visible.map((r) => (
          <div key={r.name}>
            <strong>{r.name}</strong> ·{" "}
            {[
              r.missing ? t("未注册") : !r.enabled ? t("已停用") : null,
              !r.bound ? t("未绑定") : null,
              r.enabled && !r.allowed ? t("未授权") : null,
              r.approval ? t("需审批") : null,
              r.available ? t("可用") : null,
              ...r.dependencies,
              ...r.reasons,
              !r.available ? r.reason : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </div>
        ))}
        {!visible.length && <Text>{t("没有匹配项")}</Text>}
      </div>
      <FormItem label={t("选择要处理的工具")}>
        <Select
          mode="multiple"
          allowClear
          disabled={locked || pending}
          value={selection}
          options={rows
            .filter((r) => r.bindable || r.grantable)
            .map((r) => ({value: r.name, label: r.name + (r.grantable ? t("（需授权）") : t("（仅绑定）"))}))}
          onChange={(v) => select((v as string[]) ?? [])}
        />
      </FormItem>
      <Inline wrap>
        <Button
          size="small"
          disabled={locked || pending}
          onClick={() => select(visible.filter((r) => r.bindable || r.grantable).map((r) => r.name))}
        >
          {t("选择筛选结果中可处理的工具")}
        </Button>
        <Button
          size="small"
          disabled={locked || pending || !allowlist || !fixes.length}
          onClick={() => {
            apply({
              tool_names: Array.from(new Set([...(draft.tool_names ?? agent.tool_names ?? []), ...fixes])),
            });
            select([]);
          }}
        >
          {t("补齐绑定到草稿（{0}）", String(fixes.length))}
        </Button>
        {grants.length > 0 &&
          !manual &&
          !pending &&
          !locked &&
          (draft.tool_scope ?? agent.tool_scope) === agent.tool_scope && (
            <Popconfirm
              title={t(
                "立即授权以下工具并在限定模式下绑定，取消编辑不会撤销。独立策略仍生效，请复查结果。{0}",
                grants.join("、"),
              )}
              onConfirm={grant}
            >
              <Button size="small" disabled={grants.length > 500}>
                {t("立即授权（{0}）", String(grants.length))}
              </Button>
            </Popconfirm>
          )}
      </Inline>
      {allowlist && (
        <>
          <Text strong>{t("工具版本 {0} → {1}", plan.current_version, plan.version)}</Text>
          <FormItem
            label={t("同步方式")}
            extra={t(
              "自动模式在运行前更新绑定，保留手动修改，不改变授权。固定模式锁定当前已保存的工具版本。",
            )}
          >
            <Select
              disabled={locked || pending || manual}
              value={plan.record.mode}
              onChange={(v) =>
                void preview({
                  ...params,
                  mode: v as PlanInput["mode"],
                  packages: v === "pinned" ? undefined : params.packages,
                })
              }
              options={[
                {value: "review", label: t("确认差异后同步")},
                {value: "auto", label: t("自动同步绑定")},
                {value: "pinned", label: t("固定当前版本")},
              ]}
            />
          </FormItem>
          <FormItem label={t("附加工具包")}>
            <Select
              mode="multiple"
              allowClear
              disabled={locked || pending || manual || pinned}
              value={plan.record.packages}
              onChange={(v) => void preview({...params, packages: (v as string[]) ?? []})}
              options={Object.entries(plan.packages).map(([value, list]) => ({
                value,
                label: `${plan.labels[value] ?? value} (${list.length})`,
              }))}
            />
          </FormItem>
          <FormItem label={t("排除的工具")}>
            <Select
              mode="multiple"
              allowClear
              disabled={locked || pending || manual}
              value={plan.record.excluded}
              onChange={(v) => void preview({...params, excluded: (v as string[]) ?? []})}
              options={[...plan.record.excluded, ...plan.next].map((value) => ({value, label: value}))}
            />
          </FormItem>
          <Text>
            {t(
              "新增 {0} · 移除 {1} · 手动保留 {2}",
              plan.added.join("、") || "—",
              plan.removed.join("、") || "—",
              plan.record.manual.join("、") || "—",
            )}
          </Text>
          {plan.invalid && (
            <Text>{t("模板或工具包不可用，请重新选择。{0}", plan.missing_packages.join("、"))}</Text>
          )}
          {plan.next.length > plan.limit && <Text>{t("超过绑定上限 {0}", String(plan.limit))}</Text>}
          {manual ? (
            <Text>{t("请先保存手动绑定，再同步工具包。")}</Text>
          ) : pending ? (
            <Button
              size="small"
              disabled={locked}
              onClick={() => apply({tool_sync: undefined, tool_names: undefined})}
            >
              {t("撤销草稿中的工具同步")}
            </Button>
          ) : (
            <Button
              size="small"
              disabled={locked || plan.invalid || plan.next.length > plan.limit}
              onClick={() => apply({tool_sync: {...params, revision: plan.revision}, tool_names: plan.next})}
            >
              {t("确认差异并加入草稿")}
            </Button>
          )}
        </>
      )}
    </>
  );
}
