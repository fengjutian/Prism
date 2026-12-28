import {useEffect, useState} from "react";
import {Button, Drawer, Empty, Spin, Tag} from "@prism/ui";
import {Bot, CheckCircle2, KeyRound, ShieldCheck, Wrench} from "lucide-react";
import {api} from "../../../api";
import type {Agent, AgentCapabilityReadiness, AgentTool} from "../../../types";
import {usePreferences} from "../../../preferences/Preferences";
import "./agent-overview.css";

const directoryAccessLabels = {
  deny: "禁止访问",
  read: "只读",
  edit: "允许新建和修改",
} as const;

export function AgentOverview({agent}: {agent: Agent}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [tools, setTools] = useState<AgentTool[]>([]);
  const [readiness, setReadiness] = useState<AgentCapabilityReadiness | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    let stale = false;
    setLoading(true);
    setError("");
    Promise.all([api.agentTools(agent.id), api.agentCapabilityReadiness(agent.id)])
      .then(([toolPage, capabilityReadiness]) => {
        if (stale) return;
        setTools(toolPage.items);
        setReadiness(capabilityReadiness);
      })
      .catch((cause) => {
        if (!stale) setError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [open, agent.id]);

  const access = agent.local_directory_access ?? "deny";
  return (
    <>
      <Button
        size="small"
        icon={<Bot size={14} aria-hidden="true" />}
        onClick={() => setOpen(true)}
        title={t("查看 Agent 信息")}
      >
        {t("Agent 信息")}
      </Button>
      <Drawer
        className="agent-overview-drawer"
        title={t("Agent 信息")}
        open={open}
        width="min(560px, 100vw)"
        onClose={() => setOpen(false)}
      >
        <div className="agent-overview-heading">
          <span className="agent-overview-icon" aria-hidden="true">
            <Bot size={20} />
          </span>
          <div>
            <strong>{agent.name}</strong>
            <p>{agent.description || t("暂无描述")}</p>
          </div>
          <Tag color="default">{t("只读")}</Tag>
        </div>

        <section className="agent-overview-section">
          <h3>
            <ShieldCheck size={16} />
            {t("身份与权限")}
          </h3>
          <dl className="agent-overview-facts">
            <div>
              <dt>{t("模型")}</dt>
              <dd>{agent.model}</dd>
            </div>
            <div>
              <dt>{t("Agent ID")}</dt>
              <dd>{agent.id}</dd>
            </div>
            <div>
              <dt>{t("数据级别上限")}</dt>
              <dd>{agent.sensitivity_cap ?? "L4"}</dd>
            </div>
            <div>
              <dt>{t("本地目录权限")}</dt>
              <dd>{t(directoryAccessLabels[access])}</dd>
            </div>
            <div>
              <dt>{t("目录隔离")}</dt>
              <dd>{t(agent.directory_guard_enabled ? "已开启" : "未开启")}</dd>
            </div>
          </dl>
        </section>

        <section className="agent-overview-section">
          <h3>
            <Bot size={16} />
            {t("模型与提示词")}
          </h3>
          <pre className="agent-overview-prompt">{agent.system_prompt || t("未配置系统提示词")}</pre>
        </section>

        <section className="agent-overview-section">
          <h3>
            <KeyRound size={16} />
            {t("技能与凭据")}
          </h3>
          <div className="agent-overview-group">
            <span>{t("技能")}</span>
            <div className="agent-overview-tags">
              {agent.skill_names.length ? (
                agent.skill_names.map((name) => (
                  <Tag key={name} color={readiness?.active_skills.includes(name) ? "success" : "default"}>
                    {name}
                  </Tag>
                ))
              ) : (
                <span className="muted">{t("未绑定")}</span>
              )}
            </div>
          </div>
          <div className="agent-overview-group">
            <span>{t("凭据")}</span>
            <div className="agent-overview-tags">
              {agent.secret_names?.length ? (
                agent.secret_names.map((name) => <Tag key={name}>{name}</Tag>)
              ) : (
                <span className="muted">{t("未绑定")}</span>
              )}
            </div>
          </div>
          <div className="agent-overview-group">
            <span>{t("知识库")}</span>
            <div className="agent-overview-tags">
              {agent.default_knowledge_base_ids?.length ? (
                agent.default_knowledge_base_ids.map((id) => <Tag key={id}>{id}</Tag>)
              ) : (
                <span className="muted">{t("未绑定")}</span>
              )}
            </div>
          </div>
        </section>

        <section className="agent-overview-section">
          <h3>
            <Wrench size={16} />
            {t("工具与策略")}
          </h3>
          {loading ? (
            <div className="agent-overview-loading">
              <Spin />
            </div>
          ) : error ? (
            <p className="agent-overview-error" role="alert">
              {t("工具清单加载失败：{0}", error)}
            </p>
          ) : tools.length ? (
            <ul className="agent-overview-tools">
              {tools.map((tool) => (
                <li key={tool.name}>
                  <span className="agent-overview-tool-state" aria-hidden="true">
                    {tool.allowed && tool.enabled ? <CheckCircle2 size={17} /> : <ShieldCheck size={17} />}
                  </span>
                  <div>
                    <strong>{tool.name}</strong>
                    <small>{tool.description || tool.reason}</small>
                  </div>
                  <div className="agent-overview-tags">
                    <Tag>{tool.execution_type}</Tag>
                    <Tag color={tool.allowed && tool.enabled ? "success" : "warning"}>
                      {t(tool.allowed && tool.enabled ? "已放行" : "受限")}
                    </Tag>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("这个 Agent 还没有可用的工具。")} />
          )}
        </section>
      </Drawer>
    </>
  );
}
