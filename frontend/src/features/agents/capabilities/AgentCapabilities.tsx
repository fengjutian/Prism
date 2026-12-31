import {useState} from "react";
import {Alert, Button, FormItem, Inline, Select, Text} from "@prism/ui";
import {api} from "../../../api";
import {ApiError} from "../../../client/transport";
import {tr} from "../../../preferences/translator";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent, AgentTemplateDetail, AgentTool} from "../../../types";

import {ToolDiagnostics} from "./ToolDiagnostics";
import {getPlan, type PlanInput, type SyncRequest, type ToolPlan} from "./toolPlan";

export interface CapabilityPatch {
  tool_sync?: SyncRequest;
  tool_scope?: Agent["tool_scope"];
  tool_names?: string[];
  template_sync?: {slug: string; locale: string; version: string};
  welcome_message?: Agent["welcome_message"];
  quick_prompts?: Agent["quick_prompts"];
  system_prompt?: string;
  skill_names?: string[];
  description?: string;
}

type Check = {tools: AgentTool[]; template?: AgentTemplateDetail; skills: string[]};

async function inspect(agent: Agent): Promise<Check> {
  const state = agent.template_state;
  let slug = state?.slug;
  let locale = state?.locale ?? "zh";
  if (!slug) {
    const name = agent.name === "演示文稿专家" ? "PPT 专家" : agent.name;
    for (const lang of ["zh", "en"]) {
      const matches = (await api.agentTemplates(lang)).templates.filter((item) => item.name === name);
      if (matches.length === 1) {
        slug = matches[0].slug;
        locale = lang;
        break;
      }
    }
  }
  const [page, template] = await Promise.all([
    api.agentTools(agent.id),
    slug
      ? api.agentTemplate(slug, locale).catch((e: unknown) => {
          if (e instanceof ApiError && e.status === 404) return undefined;
          throw e;
        })
      : undefined,
  ]);
  if (page.items.length !== page.total) throw new Error(tr("工具列表不完整，请重试。"));
  const skills: string[] = [];
  if (template?.bundled_skills?.length) {
    for (let offset = 0; ; ) {
      const response = await api.skills(offset, 100);
      skills.push(...response.items.filter((item) => item.enabled).map((item) => item.name));
      offset += response.items.length;
      if (!response.items.length || offset >= response.total) break;
    }
  }
  return {tools: page.items, template, skills};
}

export function capabilityPlan(agent: Agent, draft: CapabilityPatch, check: Check) {
  const template = check.template;
  const scope = draft.tool_scope ?? agent.tool_scope;
  const bound = draft.tool_names ?? agent.tool_names ?? [];
  const known = new Map(check.tools.map((item) => [item.name, item]));
  const missing = bound.filter((name) => !known.has(name));
  const wanted = template?.bundled_tools ?? [];
  const add = wanted.filter((name) => {
    const tool = known.get(name);
    return (
      scope === "allowlist" &&
      !bound.includes(name) &&
      tool?.enabled &&
      tool.allowed &&
      !tool.policy_blocked &&
      !tool.missing_dependencies?.length
    );
  });
  const unavailable = wanted.filter((name) => !known.get(name)?.enabled);
  const denied = wanted.filter((name) => {
    const tool = known.get(name);
    return tool?.enabled && (!tool.allowed || tool.policy_blocked || tool.missing_dependencies?.length);
  });
  const skills = draft.skill_names ?? agent.skill_names;
  const extras = (template?.bundled_skills ?? []).filter(
    (name) => !skills.includes(name) && check.skills.includes(name),
  );
  const inactive = (template?.bundled_skills ?? []).filter((name) => !check.skills.includes(name));
  return {scope, bound, missing, add, unavailable, denied, extras, inactive};
}

export function AgentCapabilities({
  agent,
  draft,
  apply,
  onError,
  disabled,
}: {
  agent: Agent;
  draft: CapabilityPatch;
  apply: (patch: CapabilityPatch) => void;
  onError: (e: unknown) => void;
  disabled: boolean;
}) {
  const {t} = usePreferences();
  const [check, setCheck] = useState<Check & {saved: Agent; plan: ToolPlan; input: PlanInput}>();
  const [generation, reset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState("");
  async function refresh(grants: string[] = []) {
    setResult("");
    setLoading(true);
    try {
      const saved = await api.agent(agent.id);
      const data = await inspect(saved);
      const item = data.template;
      const input: PlanInput =
        !saved.template_state?.slug && item?.version
          ? {template: {slug: item.slug, locale: item.locale, version: item.version}}
          : {};
      const plan = await getPlan(agent.id, input);
      setCheck({...data, saved, plan, input});
      if (grants.length) {
        const unresolved = grants.filter(
          (name) =>
            !data.tools.some(
              (tool) =>
                tool.name === name &&
                tool.allowed &&
                !tool.policy_blocked &&
                (saved.tool_scope === "all_allowed" || saved.tool_names?.includes(name)),
            ),
        );
        setResult(
          t(
            "授权并绑定成功 {0} 项，仍受限或未绑定：{1}",
            String(grants.length - unresolved.length),
            unresolved.join("、") || "—",
          ),
        );
      }
      reset((v) => v + 1);
    } catch (error) {
      setCheck(undefined);
      onError(error);
    } finally {
      setLoading(false);
    }
  }
  const {scope, bound, missing, denied, unavailable, extras, inactive} = capabilityPlan(
    check?.saved ?? agent,
    draft,
    check ?? {tools: [], skills: []},
  );
  const template = check?.template;
  const baseline = agent.template_state?.baseline;
  const updated = draft.template_sync?.version ?? agent.template_state?.version;

  const modified =
    draft.system_prompt !== baseline?.system_prompt && draft.system_prompt !== template?.content;
  function loadTemplate(item: AgentTemplateDetail) {
    if (!item.version) return;
    const patch: CapabilityPatch = {
      template_sync: {slug: item.slug, locale: item.locale, version: item.version},
    };
    if (!modified) patch.system_prompt = item.content;
    if (baseline) {
      if (draft.description === baseline.description) patch.description = item.description;
      if ((draft.welcome_message ?? agent.welcome_message) === baseline.welcome_message)
        patch.welcome_message = item.welcome_message;
      if (
        JSON.stringify(draft.quick_prompts ?? agent.quick_prompts) === JSON.stringify(baseline.quick_prompts)
      )
        patch.quick_prompts = item.quick_prompts;
    }
    apply(patch);
  }
  return (
    <section>
      <Inline wrap>
        <Button
          size="small"
          loading={loading}
          disabled={disabled || !!draft.tool_sync}
          onClick={() => void refresh()}
        >
          {t("检查能力与模板")}
        </Button>
        <Text type="secondary">
          {scope === "none"
            ? t("已禁用工具")
            : scope === "allowlist"
              ? t("限定 {0} 个工具", String(bound.length))
              : t("全部获准工具")}
        </Text>
      </Inline>
      {check && (
        <div className="ui-dialog-form">
          <FormItem label={t("工具使用范围")}>
            <Select
              disabled={disabled}
              value={scope}
              onChange={(value) =>
                apply({
                  tool_sync: undefined,
                  tool_scope: value as Agent["tool_scope"],
                  tool_names: value === "all_allowed" ? [] : draft.tool_sync ? undefined : draft.tool_names,
                })
              }
              options={[
                {value: "all_allowed", label: t("全部获准工具")},
                {value: "allowlist", label: t("仅限指定工具")},
                {value: "none", label: t("已禁用工具")},
              ]}
            />
          </FormItem>
          {scope === "allowlist" && (
            <FormItem label={t("指定工具")} extra={t("列表为空时不使用任何工具。保存不会修改授权规则。")}>
              <Select
                mode="multiple"
                allowClear
                disabled={disabled || !!draft.tool_sync}
                value={bound}
                onChange={(value) => apply({tool_names: (value as string[]) ?? []})}
                options={[...new Set([...bound, ...check.tools.map((tool) => tool.name)])].map((value) => ({
                  label: value,
                  value,
                }))}
              />
            </FormItem>
          )}
          {scope === "all_allowed" && agent.tool_scope !== "all_allowed" && (
            <Alert type="warning" message={t("保存后将清空绑定列表，允许使用所有符合策略的工具。")} />
          )}
          {template && (
            <Text>
              {t(
                "模板 {0} · 当前版本 {1} · 最新版本 {2}",
                template.name,
                updated ?? t("未关联"),
                template.version ?? "—",
              )}
            </Text>
          )}
          {!!unavailable.length && <Text>{t("模板工具未注册或已停用：{0}", unavailable.join("、"))}</Text>}
          {!!denied.length && <Text>{t("未授权或缺少依赖：{0}", denied.join("、"))}</Text>}
          {!!inactive.length && <Text>{t("技能未安装或已停用：{0}", inactive.join("、"))}</Text>}
          {!!missing.length && <Text>{t("绑定列表含未注册工具：{0}", missing.join("、"))}</Text>}
          {result && <Text>{result}</Text>}
          <ToolDiagnostics
            key={generation}
            agent={check.saved}
            tools={check.tools}
            initial={check.plan}
            input={check.input}
            draft={draft}
            apply={apply}
            reload={refresh}
            onError={onError}
            disabled={disabled || loading}
          />
          {!!extras.length && <Text>{t("可添加技能：{0}", extras.join("、"))}</Text>}
          {template && modified && <Text>{t("现有提示词与模板不同，更新时将保留。")}</Text>}
          <Inline wrap>
            {!!extras.length && (
              <Button
                size="small"
                disabled={disabled}
                onClick={() => apply({skill_names: [...(draft.skill_names ?? agent.skill_names), ...extras]})}
              >
                {t("补齐可用技能")}
              </Button>
            )}
            {template?.version && updated !== template.version && (
              <Button size="small" disabled={disabled} onClick={() => loadTemplate(template)}>
                {t("更新未自定义的模板字段")}
              </Button>
            )}
            {template && modified && (
              <Button
                size="small"
                disabled={disabled}
                onClick={() => apply({system_prompt: template.content})}
              >
                {t("用新版提示词替换草稿")}
              </Button>
            )}
          </Inline>
          <Text type="secondary">{t("保存后生效，不会更改工具授权。取消编辑可放弃草稿。")}</Text>
        </div>
      )}
    </section>
  );
}
