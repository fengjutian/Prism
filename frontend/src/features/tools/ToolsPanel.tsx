import {usePreferences} from "../../preferences/Preferences";
import {useCallback,useEffect,useState} from "react";
import {api} from "../../api";
import type {Agent,AgentTool,AuditLog,Me,Plugin,Tool} from "../../types";
import {time} from "../../shared/format";

const DEFAULT_SCHEMA = `{
  "type": "object",
  "properties": {
    "text": { "type": "string" }
  },
  "required": ["text"],
  "additionalProperties": false
}`;

const EXECUTOR_SCHEMA = `{
  "type": "object",
  "properties": {
    "command": { "type": "string" }
  },
  "required": ["command"],
  "additionalProperties": false
}`;

function Decision({decision}:{decision:string|null}) {
  if(!decision) return <span className="muted">-</span>;
  return <span className={decision==="deny"?"no":"ok"}>{decision}</span>;
}

export function ToolsPanel({agents,me,onError}:{agents:Agent[];me:Me|null;onError:(err:unknown)=>void}) {
  const {t,language}=usePreferences();
  const [tools,setTools]=useState<Tool[]>([]);
  const [plugins,setPlugins]=useState<Plugin[]>([]);
  const [audits,setAudits]=useState<AuditLog[]>([]);
  const [agentId,setAgentId]=useState(agents[0]?.id ?? "");
  const [agentTools,setAgentTools]=useState<AgentTool[]>([]);
  const [name,setName]=useState("");
  const [description,setDescription]=useState("");
  const [schema,setSchema]=useState(DEFAULT_SCHEMA);
  const [executionType,setExecutionType]=useState<"builtin"|"executor">("builtin");
  const [runtime,setRuntime]=useState<"shell"|"python">("shell");
  const [image,setImage]=useState("");
  const [needsApproval,setNeedsApproval]=useState(false);
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);

  const canWriteTools = me?.permissions.includes("write:tools") ?? false;
  const canWritePolicy = me?.permissions.includes("write:policy") ?? false;

  const reload = useCallback(async () => {
    try {
      const [toolPage,auditPage,pluginList] = await Promise.all([
        api.tools(),
        api.auditLogs(20),
        // 插件端点不可用时降级为空列表，不让整个工具面板挂掉。
        api.plugins().catch(() => [] as Plugin[]),
      ]);
      setTools(toolPage.items);
      setAudits(auditPage.items);
      setPlugins(pluginList);
    } catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  const reloadAgentTools = useCallback(async (id:string) => {
    if(!id) { setAgentTools([]); return; }
    try { setAgentTools((await api.agentTools(id)).items); }
    catch(err) { onError(err); }
  },[onError]);

  useEffect(() => { reload(); },[reload]);
  useEffect(() => { reloadAgentTools(agentId); },[agentId,reloadAgentTools]);

  function changeType(next:"builtin"|"executor") {
    setExecutionType(next);
    setSchema(next==="executor" ? EXECUTOR_SCHEMA : DEFAULT_SCHEMA);
  }

  async function register(event:React.FormEvent) {
    event.preventDefault();
    if(!name.trim()) return;

    let parsed:Record<string,unknown>;
    try { parsed = JSON.parse(schema) as Record<string,unknown>; }
    catch { onError(new Error(t("input_schema 不是合法 JSON"))); return; }

    setBusy(true);
    try {
      const payload:{name:string;description?:string;input_schema:Record<string,unknown>;execution_type:"builtin"|"executor";config?:Record<string,unknown>;requires_approval?:boolean} = {
        name:name.trim(), description:description.trim(), input_schema:parsed, execution_type:executionType,
        requires_approval: needsApproval,
      };
      if(executionType==="executor") {
        payload.config = {runtime, ...(image.trim() ? {image:image.trim()} : {})};
      }
      await api.createTool(payload);
      setName(""); setDescription("");
      await reload(); await reloadAgentTools(agentId);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function toggle(tool:Tool) {
    setBusy(true);
    try {
      await api.updateTool(tool.id,{enabled:!tool.enabled});
      await reload(); await reloadAgentTools(agentId);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function installPlugin(plugin:Plugin) {
    setBusy(true);
    try {
      await api.registerPlugin(plugin.name);
      await reload(); await reloadAgentTools(agentId);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function decide(toolName:string,effect:"allow"|"deny") {
    if(!agentId) return;
    setBusy(true);
    try {
      await api.createPolicyRule({agent_id:agentId,tool_name:toolName,effect,priority:100});
      await reloadAgentTools(agentId); await reload();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>{t("注册工具")}</h3>
      {canWriteTools
        ? <form className="stack" onSubmit={register}>
            <input className="field" value={name} onChange={e => setName(e.target.value)} placeholder={t("工具名，例如 echo")} />
            <input className="field" value={description} onChange={e => setDescription(e.target.value)} placeholder={t("描述")} />
            <label className="muted" htmlFor="tool-type">{t("类型")}</label>
            <select id="tool-type" className="field" value={executionType} onChange={e => changeType(e.target.value as "builtin"|"executor")}>
              <option value="builtin">{t("builtin（内建实现）")}</option>
              <option value="executor">{t("executor（Docker 隔离执行）")}</option>
            </select>
            {executionType==="executor" && <>
              <label className="muted" htmlFor="tool-runtime">{t("运行时")}</label>
              <select id="tool-runtime" className="field" value={runtime} onChange={e => setRuntime(e.target.value as "shell"|"python")}>
                <option value="shell">shell</option>
                <option value="python">python</option>
              </select>
              <input className="field" value={image} onChange={e => setImage(e.target.value)} placeholder={t("镜像（可选，默认 python:3.12-slim）")} />
            </>}
            <textarea className="field mono" rows={9} spellCheck={false} value={schema} onChange={e => setSchema(e.target.value)} />
            <small className="muted">
              {executionType==="executor"
                ? t("命令由模型调用时给出，仍需策略放行；服务端要启用 EXECUTOR_ENABLED。")
                : t("内建实现只有 echo 与 current_time；注册其它名字不会获得执行能力。")}
            </small>
            <label className="check">
          <input type="checkbox" checked={needsApproval}
            onChange={e => setNeedsApproval(e.target.checked)} />
          {t("执行前需要人工审批")}
        </label>
        <button className="primary" type="submit" disabled={busy || !name.trim()}>{t("注册工具")}</button>
          </form>
        : <p className="muted">{t("当前角色只读，注册工具需要 admin。")}</p>}

      <h3>{t("已注册")}</h3>
      {tools.map(tool => <div key={tool.id} className="row">
        <div>
          <b>{tool.name}</b>
          <small className="muted">{tool.execution_type}{tool.enabled ? "" : t(" · 已停用")}</small>
        </div>
        <button className="ghost" disabled={!canWriteTools || busy} onClick={() => toggle(tool)}>
          {tool.enabled ? t("停用") : t("启用")}
        </button>
      </div>)}
      {!tools.length && <p className="muted">{loading ? t("加载中…") : t("还没有注册任何工具。")}</p>}

      <h3>{t("插件目录")}</h3>
      <small className="muted">
        {t("插件由运维放在服务端插件目录里，界面只能发现与装上，不能上传插件代码。")}
      </small>
      {plugins.map(plugin => <div key={plugin.name} className="row">
        <div>
          <b>{plugin.name}</b>
          <small className="muted">
            {plugin.description || t("（无描述）")}
            {plugin.permissions.length ? ` · ${plugin.permissions.join("、")}` : ""}
            {plugin.requires_approval ? t(" · 需人工审批") : ""}
            {plugin.read_only ? t(" · 只读") : ""}
          </small>
        </div>
        <button className="ghost" disabled={!canWriteTools || busy || plugin.installed}
          onClick={() => installPlugin(plugin)}>
          {plugin.installed ? t("已装上") : t("装上")}
        </button>
      </div>)}
      {!plugins.length && <p className="muted">
        {loading ? t("加载中…") : t("插件目录里没有可用插件。")}
      </p>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{t("策略与审计")}</b><small>{t("按 Agent 维护工具授权（默认拒绝）")}</small></div>
        <span>● {me?.role ?? "?"}</span>
      </div>
      <div className="panel-body">
        <label className="muted" htmlFor="agent-select">AGENT</label>
        <select id="agent-select" className="field" value={agentId} onChange={e => setAgentId(e.target.value)}>
          {agents.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>

        <table className="table">
          <thead>
            <tr><th>{t("工具")}</th><th>{t("可用")}</th><th>{t("裁决原因")}</th><th>{t("授权")}</th></tr>
          </thead>
          <tbody>
            {agentTools.map(item => <tr key={item.name}>
              <td>{item.name}</td>
              <td>{item.allowed ? <span className="ok">{t("允许")}</span> : <span className="no">{t("拒绝")}</span>}</td>
              <td className="muted small">{item.reason}</td>
              <td className="actions">
                <button className="ghost" disabled={!canWritePolicy || busy} onClick={() => decide(item.name,"allow")}>{t("允许")}</button>
                <button className="ghost" disabled={!canWritePolicy || busy} onClick={() => decide(item.name,"deny")}>{t("拒绝")}</button>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!agentTools.length && <p className="muted">{t("该 Agent 名下还没有可展示的工具。")}</p>}
        <h3>{t("最近审计")}</h3>
        <ul className="feed">
          {audits.map(entry => <li key={entry.id}>
            <code>{entry.action}</code> <Decision decision={entry.decision} /> {entry.resource}
            <small className="muted"> · {entry.actor} · {time(entry.created_at,language)}</small>
          </li>)}
        </ul>
        {!audits.length && <p className="muted">{loading ? t("加载中…") : t("暂无审计记录。")}</p>}
      </div>
    </section>
  </div>;
}
