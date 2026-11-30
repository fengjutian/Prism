import {useCallback,useEffect,useRef,useState} from "react";
import {api,downloadArtifact,downloadBackup,downloadUsageXlsx} from "./api";
import type {Agent,AgentTool,AgentVersion,Approval,Artifact,AuditLog,AuditVerify,ContextBreakdown,ContextTrim,CronJob,KnowledgeBase,KnowledgeDocument,KnowledgeSearchHit,Me,Memory as MemoryRow,Membership,Plugin,Run,RunEvent,SearchHit,SearchResponse,Skill,SlashCommand,Tenant,Tool,UsageBreakdown,UsageBucket,UsageOverview} from "./types";

const ROLES = ["viewer", "developer", "admin"] as const;
type Role = (typeof ROLES)[number];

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

function shortId(id:string):string {
  return id.length > 14 ? `${id.slice(0,14)}…` : id;
}

function time(iso:string):string {
  return new Date(iso).toLocaleString();
}

function num(n:number):string {
  return n.toLocaleString("zh-CN");
}

/** 从运行事件里取最后一次的上下文占用分解。

 * 事件按 seq 递增，`model.request` 每轮一次，所以最后一条带 context 的
 * 事件就是「最后一次请求发给模型前」的占用情况。 */
function latestBreakdown(events:RunEvent[]):ContextBreakdown|null {
  let found:ContextBreakdown|null = null;
  for(const event of events) {
    const ctx = event.payload.context;
    if(ctx && typeof ctx==="object") found = ctx as ContextBreakdown;
  }
  return found;
}

/** 最后一次工具循环裁剪（stage=tool_loop）。 */
function latestTrim(events:RunEvent[]):ContextTrim|null {
  let found:ContextTrim|null = null;
  for(const event of events) {
    if(event.type!=="context.trimmed") continue;
    const payload = event.payload as {stage?:string};
    if(payload.stage!=="tool_loop") continue;
    found = event.payload as unknown as ContextTrim;
  }
  return found;
}

function ContextBreakdownCard({context,trim}:{context:ContextBreakdown;trim:ContextTrim|null}) {
  const parts = context.system_parts_known
    ? ([
      ["Agent 提示", context.agent_prompt_chars],
      ["技能", context.skills_chars],
      ["模式提示", context.mode_hint_chars],
      ["长期记忆", context.memory_chars],
      ["历史摘要", context.summary_chars],
    ] as [string,number][])
    : [];
  const over = context.used_chars-context.budget_chars;
  return <div className="breakdown">
    <h3>上下文占用分解</h3>
    <p className="muted small">
      预算 {num(context.budget_chars)} 字符 · 消息实际 {num(context.used_chars)} · 请求合计 {num(context.request_chars)}
      {context.over_budget
        ? <span className="no"> · 超出预算 {num(over)}</span>
        : <span className="ok"> · 在预算内</span>}
    </p>
    <table className="table">
      <thead><tr><th>项</th><th>字符数</th></tr></thead>
      <tbody>
        <tr><td>系统提示</td><td>{num(context.system_chars)}</td></tr>
        {parts.map(([label,value]) => <tr key={label}><td className="muted">· {label}</td><td className="muted">{num(value)}</td></tr>)}
        <tr><td>对话历史</td><td>{num(context.history_chars)}</td></tr>
        <tr><td>工具结果</td><td>{num(context.tool_result_chars)}</td></tr>
        <tr><td>结构开销</td><td>{num(context.overhead_chars)}</td></tr>
        <tr><td><b>消息合计</b></td><td><b>{num(context.used_chars)}</b></td></tr>
        <tr><td>工具定义（预算外）</td><td>{num(context.tool_spec_chars)}</td></tr>
      </tbody>
    </table>
    <p className="muted small">
      消息 {num(context.kept_messages)} 条
      {context.dropped_messages>0 && ` · 已丢弃 ${num(context.dropped_messages)} 条历史`}
      {context.truncated_newest && " · 最新一条已被截断"}
      {!context.system_parts_known && " · 系统提示构成不可还原（从检查点续跑）"}
    </p>
    {trim && <p className="muted small">
      本次运行裁剪过：丢掉 {num(trim.dropped_tool_groups ?? 0)} 组旧工具结果、
      {num(trim.dropped_history_messages ?? 0)} 条历史，压掉 {num(trim.truncated_tool_results ?? 0)} 条工具结果内容，
      省下 {num(trim.saved_chars ?? 0)} 字符
      {trim.still_over_budget && <span className="no"> · 裁完仍超预算</span>}
    </p>}
    <p className="muted small">
      字符口径：预算约束单次请求的消息总量（历史 + 工具结果），超了就裁；
      工具定义不计入预算，也不能被裁掉。
    </p>
  </div>;
}

function Decision({decision}:{decision:string|null}) {
  if(!decision) return <span className="muted">-</span>;
  return <span className={decision==="deny"?"no":"ok"}>{decision}</span>;
}

export function ToolsPanel({agents,me,onGotoAudit,onError}:{agents:Agent[];me:Me|null;onGotoAudit:()=>void;onError:(err:unknown)=>void}) {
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
  const [network,setNetwork]=useState("");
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
    catch { onError(new Error("input_schema 不是合法 JSON")); return; }

    setBusy(true);
    try {
      const payload:{name:string;description?:string;input_schema:Record<string,unknown>;execution_type:"builtin"|"executor";config?:Record<string,unknown>;requires_approval?:boolean} = {
        name:name.trim(), description:description.trim(), input_schema:parsed, execution_type:executionType,
        requires_approval: needsApproval,
      };
      if(executionType==="executor") {
        payload.config = {runtime, ...(image.trim() ? {image:image.trim()} : {}), ...(network.trim() ? {network:network.trim()} : {})};
      }
      await api.createTool(payload);
      setName(""); setDescription(""); setNetwork("");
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
      <h3>注册工具</h3>
      {canWriteTools
        ? <form className="stack" onSubmit={register}>
            <input className="field" value={name} onChange={e => setName(e.target.value)} placeholder="工具名，例如 echo" />
            <input className="field" value={description} onChange={e => setDescription(e.target.value)} placeholder="描述" />
            <label className="muted" htmlFor="tool-type">类型</label>
            <select id="tool-type" className="field" value={executionType} onChange={e => changeType(e.target.value as "builtin"|"executor")}>
              <option value="builtin">builtin（内建实现）</option>
              <option value="executor">executor（Docker 隔离执行）</option>
            </select>
            {executionType==="executor" && <>
              <label className="muted" htmlFor="tool-runtime">运行时</label>
              <select id="tool-runtime" className="field" value={runtime} onChange={e => setRuntime(e.target.value as "shell"|"python")}>
                <option value="shell">shell</option>
                <option value="python">python</option>
              </select>
              <input className="field" value={image} onChange={e => setImage(e.target.value)} placeholder="镜像（可选，默认 python:3.12-slim）" />
              <input className="field" value={network} onChange={e => setNetwork(e.target.value)}
                placeholder="网络（可选，默认禁网；须在 EXECUTOR_NETWORK_ALLOWLIST 内）" />
              <small className="muted">
                留空即完全禁网。填了网络名必须已在服务端白名单里，否则注册会被拒。
                host 网络永远不可用。
              </small>
            </>}
            <textarea className="field mono" rows={9} spellCheck={false} value={schema} onChange={e => setSchema(e.target.value)} />
            <small className="muted">
              {executionType==="executor"
                ? "命令由模型调用时给出，仍需策略放行；服务端要启用 EXECUTOR_ENABLED。"
                : "内建实现只有 echo 与 current_time；注册其它名字不会获得执行能力。"}
            </small>
            <label className="check">
          <input type="checkbox" checked={needsApproval}
            onChange={e => setNeedsApproval(e.target.checked)} />
          执行前需要人工审批
        </label>
        <button className="primary" type="submit" disabled={busy || !name.trim()}>注册工具</button>
          </form>
        : <p className="muted">当前角色只读，注册工具需要 admin。</p>}

      <h3>已注册</h3>
      {tools.map(tool => <div key={tool.id} className="row">
        <div>
          <b>{tool.name}</b>
          <small className="muted">{tool.execution_type}{tool.enabled ? "" : " · 已停用"}</small>
        </div>
        <button className="ghost" disabled={!canWriteTools || busy} onClick={() => toggle(tool)}>
          {tool.enabled ? "停用" : "启用"}
        </button>
      </div>)}
      {!tools.length && <p className="muted">{loading ? "加载中…" : "还没有注册任何工具。"}</p>}

      <h3>插件目录</h3>
      <small className="muted">
        插件由运维放在服务端插件目录里，界面只能发现与装上，不能上传插件代码。
      </small>
      {plugins.map(plugin => <div key={plugin.name} className="row">
        <div>
          <b>{plugin.name}</b>
          <small className="muted">
            {plugin.description || "（无描述）"}
            {plugin.permissions.length ? ` · ${plugin.permissions.join("、")}` : ""}
            {plugin.requires_approval ? " · 需人工审批" : ""}
            {plugin.read_only ? " · 只读" : ""}
          </small>
        </div>
        <button className="ghost" disabled={!canWriteTools || busy || plugin.installed}
          onClick={() => installPlugin(plugin)}>
          {plugin.installed ? "已装上" : "装上"}
        </button>
      </div>)}
      {!plugins.length && <p className="muted">
        {loading ? "加载中…" : "插件目录里没有可用插件。"}
      </p>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>策略与审计</b><small>按 Agent 维护工具授权（默认拒绝）</small></div>
        <span>● {me?.role ?? "?"}</span>
      </div>
      <div className="panel-body">
        <label className="muted" htmlFor="agent-select">AGENT</label>
        <select id="agent-select" className="field" value={agentId} onChange={e => setAgentId(e.target.value)}>
          {agents.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>

        <table className="table">
          <thead>
            <tr><th>工具</th><th>可用</th><th>裁决原因</th><th>授权</th></tr>
          </thead>
          <tbody>
            {agentTools.map(item => <tr key={item.name}>
              <td>{item.name}</td>
              <td>{item.allowed ? <span className="ok">允许</span> : <span className="no">拒绝</span>}</td>
              <td className="muted small">{item.reason}</td>
              <td className="actions">
                <button className="ghost" disabled={!canWritePolicy || busy} onClick={() => decide(item.name,"allow")}>允许</button>
                <button className="ghost" disabled={!canWritePolicy || busy} onClick={() => decide(item.name,"deny")}>拒绝</button>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!agentTools.length && <p className="muted">该 Agent 名下还没有可展示的工具。</p>}
        <h3>最近审计</h3>
        <ul className="feed">
          {audits.slice(0,5).map(entry => <li key={entry.id}>
            <code>{entry.action}</code> <Decision decision={entry.decision} /> {entry.resource}
            <small className="muted"> · {entry.actor} · {time(entry.created_at)}</small>
          </li>)}
        </ul>
        {!audits.length && <p className="muted">{loading ? "加载中…" : "暂无审计记录。"}</p>}
        {/* 完整审计在专门的视图里看（可筛选、可分页、还有链校验）。
            这里只留最近几条当上下文，不再重复一份完整列表。 */}
        <button className="ghost" onClick={onGotoAudit}>查看完整审计 →</button>
      </div>
    </section>
  </div>;
}

export function RunsPanel({agents,onError}:{agents:Agent[];onError:(err:unknown)=>void}) {
  const [runs,setRuns]=useState<Run[]>([]);
  const [agentId,setAgentId]=useState("");
  const [selected,setSelected]=useState<Run|null>(null);
  const [events,setEvents]=useState<RunEvent[]>([]);
  const [loading,setLoading]=useState(true);
  const breakdown=latestBreakdown(events);
  const trim=latestTrim(events);

  const reload = useCallback(async () => {
    try { setRuns((await api.runs(agentId || undefined,30)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[agentId,onError]);

  useEffect(() => { reload(); },[reload]);

  async function open(run:Run) {
    setSelected(run);
    try { setEvents((await api.runEvents(run.id)).items); }
    catch(err) { onError(err); }
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>运行记录</h3>
      <select className="field" value={agentId} onChange={e => setAgentId(e.target.value)}>
        <option value="">全部 Agent</option>
        {agents.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>
      <button className="ghost" onClick={reload}>刷新</button>
      {runs.map(run => <button key={run.id} className={`session ${selected?.id===run.id?"active":""}`} onClick={() => open(run)}>
        <span className={run.status==="succeeded"?"ok":run.status==="failed"?"no":"muted"}>●</span> {shortId(run.id)}
        <small className="muted"> · {time(run.started_at)}</small>
      </button>)}
      {!runs.length && <p className="muted">{loading ? "加载中…" : "还没有运行记录。发一条消息即可产生。"}</p>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{selected ? shortId(selected.id) : "选择一条运行"}</b>
          <small>{selected ? `${selected.status} · ${selected.iterations} 轮 · ${selected.tool_calls} 次工具调用` : "查看事件流"}</small>
        </div>
        <span>● {selected?.status ?? "idle"}</span>
      </div>
      <div className="panel-body">
        {selected && <>
          {selected.error_code && <p className="muted">错误：<span className="no">{selected.error_code}</span> {selected.error_message}</p>}
          {breakdown && <ContextBreakdownCard context={breakdown} trim={trim}/>}
          <h3>事件流</h3>
          <ol className="feed">
            {events.map(event => <li key={event.id}>
              <code>#{event.seq} {event.type}</code>
              <small className="muted"> · {time(event.created_at)}</small>
              <pre className="payload">{JSON.stringify(event.payload)}</pre>
            </li>)}
          </ol>
          {!events.length && <p className="muted">该运行没有事件。</p>}
        </>}
        {!selected && <p className="muted">从左侧选择一条运行记录，查看它做过什么。</p>}
      </div>
    </section>
  </div>;
}

export function OrganizationPanel({me,onError}:{me:Me|null;onError:(err:unknown)=>void}) {
  const [tenant,setTenant]=useState<Tenant|null>(null);
  const [members,setMembers]=useState<Membership[]>([]);
  const [subject,setSubject]=useState("");
  const [role,setRole]=useState<Role>("viewer");
  const [newTenantId,setNewTenantId]=useState("");
  const [newTenantName,setNewTenantName]=useState("");
  const [backupResult,setBackupResult]=useState<{created:Record<string,number>;skipped:Record<string,number>}|null>(null);
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);

  const canManage = me?.permissions.includes("write:members") ?? false;
  // 备份接口要的是 write:agents（与后端 backup_routes 的要求一致）
  const canBackup = me?.permissions.includes("write:agents") ?? false;

  const reload = useCallback(async () => {
    try {
      const [current,page] = await Promise.all([api.currentTenant(),api.memberships()]);
      setTenant(current);
      setMembers(page.items);
    } catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(() => { reload(); },[reload]);

  async function addMember(event:React.FormEvent) {
    event.preventDefault();
    if(!subject.trim()) return;
    setBusy(true);
    try {
      await api.addMembership({subject:subject.trim(),role});
      setSubject("");
      await reload();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function changeRole(membership:Membership,next:Role) {
    setBusy(true);
    try {
      await api.updateMembership(membership.id,next);
      await reload();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function remove(membership:Membership) {
    setBusy(true);
    try {
      await api.removeMembership(membership.id);
      await reload();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function createTenant(event:React.FormEvent) {
    event.preventDefault();
    if(!newTenantId.trim()) return;
    setBusy(true);
    try {
      await api.createTenant({
        id:newTenantId.trim(),
        name:newTenantName.trim() || newTenantId.trim(),
      });
      setNewTenantId("");
      setNewTenantName("");
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function exportBackup() {
    setBusy(true);
    try { await downloadBackup(); }
    catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function importBackup(event:React.ChangeEvent<HTMLInputElement>) {
    const file=event.target.files?.[0];
    // 先清空，重复选同一个文件也能再次触发 change
    event.target.value="";
    if(!file) return;
    setBusy(true);
    try {
      const payload=JSON.parse(await file.text()) as unknown;
      const result=await api.importBackup(payload);
      setBackupResult(result);
      await reload();
    } catch(err) {
      onError(err instanceof SyntaxError ? new Error("备份文件不是合法 JSON") : err);
    }
    finally { setBusy(false); }
  }

  function backupCounts(result:{created:Record<string,number>;skipped:Record<string,number>}){
    const parts:string[]=[];
    for(const [kind,count] of Object.entries(result.created)){
      if(count) parts.push(`新建 ${count} 个${kind}`);
    }
    for(const [kind,count] of Object.entries(result.skipped)){
      if(count) parts.push(`跳过 ${count} 个${kind}`);
    }
    return parts.length ? parts.join(" · ") : "没有可导入的内容";
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>当前租户</h3>
      {tenant
        ? <div className="row">
            <div>
              <b>{tenant.name}</b>
              <small className="muted"><code>{tenant.id}</code> · {tenant.status}</small>
            </div>
            <span className={tenant.status==="active"?"ok":"no"}>●</span>
          </div>
        : <p className="muted">加载中…</p>}

      <h3>开通新租户</h3>
      {canManage
        ? <form className="stack" onSubmit={createTenant}>
            <input className="field" value={newTenantId} onChange={e => setNewTenantId(e.target.value)}
              placeholder="租户 ID，例如 acme" />
            <input className="field" value={newTenantName} onChange={e => setNewTenantName(e.target.value)}
              placeholder="显示名称（可选）" />
            <small className="muted">
              开通后还需要为该租户签发 API Key（POST /api-keys 带 tenant_id）才能使用。
            </small>
            <button className="primary" type="submit" disabled={busy || !newTenantId.trim()}>开通租户</button>
          </form>
        : <p className="muted">当前角色无权开通租户（需要 admin）。</p>}

      <h3>备份与恢复</h3>
      {canBackup
        ? <>
            <div className="inline-form">
              <button className="ghost" disabled={busy} onClick={exportBackup}>导出本租户备份</button>
              <label className="ghost file-label">
                导入备份文件
                <input type="file" accept="application/json,.json" disabled={busy}
                  onChange={importBackup} />
              </label>
            </div>
            <small className="muted">
              导出的是本租户的配置与数据（不含密钥、运行记录、审计）。
              导入是 merge 语义：新建实体、同名技能与工具跳过，不覆盖现有数据。
            </small>
            {backupResult && <small className="muted">上次导入：{backupCounts(backupResult)}</small>}
          </>
        : <p className="muted">当前角色无权备份（需要 write:agents）。</p>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>成员</b><small>OIDC 用户的角色以此处为准，会覆盖 token 里的 claim</small></div>
        <span>● {me?.role ?? "?"}</span>
      </div>
      <div className="panel-body">
        {canManage
          ? <form className="stack" onSubmit={addMember}>
              <div className="inline-form">
                <input className="field" value={subject} onChange={e => setSubject(e.target.value)}
                  placeholder="成员标识，例如 oidc:user-1" />
                <select className="field compact" value={role} onChange={e => setRole(e.target.value as Role)}>
                  {ROLES.map(item => <option key={item} value={item}>{item}</option>)}
                </select>
                <button className="primary" type="submit" disabled={busy || !subject.trim()}>加入</button>
              </div>
            </form>
          : <p className="muted">当前角色无权管理成员（需要 admin）。</p>}

        <table className="table">
          <thead>
            <tr><th>成员</th><th>角色</th><th>加入时间</th><th></th></tr>
          </thead>
          <tbody>
            {members.map(item => <tr key={item.id}>
              <td><code>{item.subject}</code></td>
              <td>
                {canManage
                  ? <select className="field compact" value={item.role} disabled={busy}
                      onChange={e => changeRole(item,e.target.value as Role)}>
                      {ROLES.map(option => <option key={option} value={option}>{option}</option>)}
                    </select>
                  : item.role}
              </td>
              <td className="muted small">{time(item.created_at)}</td>
              <td className="actions">
                <button className="ghost" disabled={!canManage || busy} onClick={() => remove(item)}>移除</button>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!members.length && <p className="muted">{loading ? "加载中…" : "该租户还没有成员。"}</p>}
      </div>
    </section>
  </div>;
}

export function CronPanel({agents,onError}:{agents:Agent[];onError:(err:unknown)=>void}) {
  const [agentId,setAgentId]=useState(agents[0]?.id ?? "");
  const [jobs,setJobs]=useState<CronJob[]>([]);
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);
  const [name,setName]=useState("每日汇报");
  const [prompt,setPrompt]=useState("用三句话总结今天的进展。");
  const [schedule,setSchedule]=useState("0 9 * * *");

  useEffect(()=>{ if(!agentId&&agents[0]) setAgentId(agents[0].id); },[agentId,agents]);

  const reload = useCallback(async () => {
    if(!agentId) return;
    try { setJobs((await api.cronJobs(agentId)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[agentId,onError]);

  useEffect(()=>{ reload(); },[reload]);

  async function create(event:React.FormEvent){
    event.preventDefault();
    if(!agentId||!prompt.trim()||!schedule.trim()) return;
    setBusy(true);
    try{
      await api.createCronJob(agentId,{name:name.trim()||"scheduled job",prompt:prompt.trim(),schedule:schedule.trim()});
      await reload();
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function toggle(job:CronJob){
    setBusy(true);
    try{ await api.updateCronJob(job.id,{enabled:!job.enabled}); await reload(); }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function runNow(job:CronJob){
    setBusy(true);
    try{ await api.runCronJobNow(job.id); await reload(); }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function remove(job:CronJob){
    setBusy(true);
    try{ await api.deleteCronJob(job.id); await reload(); }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>新建定时任务</h3>
      <form className="stack" onSubmit={create}>
        <select className="field" value={agentId} onChange={e=>setAgentId(e.target.value)}>
          {agents.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <input className="field" value={name} onChange={e=>setName(e.target.value)} placeholder="任务名称" />
        <input className="field" value={schedule} onChange={e=>setSchedule(e.target.value)}
          placeholder="cron 表达式，例如 0 9 * * *" />
        <textarea className="field" rows={3} value={prompt} onChange={e=>setPrompt(e.target.value)}
          placeholder="每次执行时发给 Agent 的提示词" />
        <small className="muted">5 段 cron（分 时 日 月 周），按 UTC 解释；也支持 @daily / @hourly。</small>
        <button className="primary" type="submit" disabled={busy || !prompt.trim() || !schedule.trim()}>
          创建任务
        </button>
      </form>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>定时任务</b><small>由服务端调度循环触发，进程停止则不会执行</small></div>
      </div>
      <div className="panel-body">
        <table className="table">
          <thead>
            <tr><th>名称</th><th>表达式</th><th>下次执行</th><th>上次状态</th><th></th></tr>
          </thead>
          <tbody>
            {jobs.map(job=><tr key={job.id}>
              <td>{job.name}</td>
              <td><code>{job.schedule}</code></td>
              <td className="muted small">{time(job.next_run_at)}</td>
              <td>
                <span className={job.last_status==="succeeded"?"ok":job.last_status?"no":""}>
                  {job.last_status ?? "未执行"}
                </span>
              </td>
              <td className="actions">
                <button className="ghost" disabled={busy} onClick={()=>runNow(job)}>立即执行</button>
                <button className="ghost" disabled={busy} onClick={()=>toggle(job)}>
                  {job.enabled?"停用":"启用"}
                </button>
                <button className="ghost" disabled={busy} onClick={()=>remove(job)}>删除</button>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!jobs.length && <p className="muted">{loading ? "加载中…" : "还没有定时任务。"}</p>}
      </div>
    </section>
  </div>;
}

export function ApprovalPanel({onError,onChanged}:{onError:(err:unknown)=>void;onChanged?:()=>void}) {
  const [items,setItems]=useState<Approval[]>([]);
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);

  const reload = useCallback(async () => {
    try { setItems((await api.approvals()).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ reload(); },[reload]);

  async function decide(item:Approval, action:"approve"|"reject"){
    setBusy(true);
    try{
      if(action==="approve") await api.approve(item.id);
      else await api.reject(item.id,"前端拒绝");
      await reload();
      onChanged?.();
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>人工审批</h3>
      <p className="muted">
        标记了「需要审批」的工具，在真正执行前会停下来等人确认。
        批准后工具执行，并从检查点续跑同一次运行；拒绝则把结果告诉模型，让它自行收尾。
      </p>
      <button className="ghost" onClick={()=>reload()} disabled={busy}>刷新</button>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>待审批</b><small>{items.length} 条等待处理</small></div>
      </div>
      <div className="panel-body">
        {items.map(item=><div className="approval-card" key={item.id}>
          <div className="approval-head">
            <b>{item.tool_name}</b>
            <small className="muted">{time(item.created_at)}</small>
          </div>
          <pre className="approval-args">{JSON.stringify(item.arguments,null,2)}</pre>
          <div className="actions">
            <button className="primary" disabled={busy} onClick={()=>decide(item,"approve")}>批准并执行</button>
            <button className="ghost" disabled={busy} onClick={()=>decide(item,"reject")}>拒绝</button>
          </div>
        </div>)}
        {!items.length && <p className="muted">{loading ? "加载中…" : "没有待审批的调用。"}</p>}
      </div>
    </section>
  </div>;
}

export function MemoryPanel({agents,onError}:{agents:Agent[];onError:(err:unknown)=>void}) {
  const [items,setItems]=useState<MemoryRow[]>([]);
  const [content,setContent]=useState("");
  const [scope,setScope]=useState("");
  const [query,setQuery]=useState("");
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);

  const reload = useCallback(async (q?:string) => {
    try { setItems((await api.memories(q)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ reload(); },[reload]);

  async function add(event:React.FormEvent){
    event.preventDefault();
    if(!content.trim()) return;
    setBusy(true);
    try{
      await api.createMemory({content:content.trim(), agent_id:scope||undefined});
      setContent("");
      await reload(query||undefined);
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function remove(item:MemoryRow){
    setBusy(true);
    try{ await api.deleteMemory(item.id); await reload(query||undefined); }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>记一条</h3>
      <form className="stack" onSubmit={add}>
        <textarea className="field" rows={4} value={content} onChange={e=>setContent(e.target.value)}
          placeholder="值得跨会话记住的事实，例如：项目统一使用深色主题" />
        <select className="field" value={scope} onChange={e=>setScope(e.target.value)}>
          <option value="">租户级（所有 Agent 可见）</option>
          {agents.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <button className="primary" type="submit" disabled={busy || !content.trim()}>保存记忆</button>
      </form>
      <h3>检索</h3>
      <div className="inline-form">
        <input className="field" value={query} onChange={e=>setQuery(e.target.value)} placeholder="按关键词过滤" />
        <button className="ghost" type="button" onClick={()=>reload(query||undefined)} disabled={busy}>搜索</button>
      </div>
      <p className="muted">
        运行时按词法相关度自动注入相关条目（最多 5 条）。这是关键词召回，不是语义检索。
      </p>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>长期记忆</b><small>{items.length} 条</small></div>
      </div>
      <div className="panel-body">
        <table className="table">
          <thead><tr><th>内容</th><th>范围</th><th>时间</th><th></th></tr></thead>
          <tbody>
            {items.map(item=><tr key={item.id}>
              <td>{item.content}</td>
              <td className="muted small">{item.agent_id ? "Agent" : "租户"}</td>
              <td className="muted small">{time(item.created_at)}</td>
              <td className="actions">
                <button className="ghost" disabled={busy} onClick={()=>remove(item)}>删除</button>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!items.length && <p className="muted">{loading ? "加载中…" : "还没有记忆。"}</p>}
      </div>
    </section>
  </div>;
}

export function KnowledgePanel({me,onError}:{me:Me|null;onError:(err:unknown)=>void}) {
  const [bases,setBases]=useState<KnowledgeBase[]>([]);
  const [selectedId,setSelectedId]=useState("");
  const [documents,setDocuments]=useState<KnowledgeDocument[]>([]);
  const [hits,setHits]=useState<KnowledgeSearchHit[]>([]);
  const [baseName,setBaseName]=useState("");
  const [baseDescription,setBaseDescription]=useState("");
  const [documentName,setDocumentName]=useState("");
  const [documentContent,setDocumentContent]=useState("");
  const [query,setQuery]=useState("");
  const [searched,setSearched]=useState(false);
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);

  // 知识库的写权限与 Agent 同一档（后端用 write:agents 校验）
  const canWrite = me?.permissions.includes("write:agents") ?? false;
  const selected = bases.find(item=>item.id===selectedId) ?? null;

  const reloadBases = useCallback(async () => {
    try { setBases((await api.knowledgeBases()).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  const reloadDocuments = useCallback(async (baseId:string) => {
    if(!baseId) { setDocuments([]); return; }
    try { setDocuments((await api.knowledgeDocuments(baseId)).items); }
    catch(err) { onError(err); }
  },[onError]);

  useEffect(()=>{ reloadBases(); },[reloadBases]);
  useEffect(()=>{ reloadDocuments(selectedId); setHits([]); setSearched(false); },[selectedId,reloadDocuments]);

  async function createBase(event:React.FormEvent) {
    event.preventDefault();
    if(!baseName.trim()) return;
    setBusy(true);
    try {
      const created = await api.createKnowledgeBase({name:baseName.trim(), description:baseDescription.trim()});
      setBaseName(""); setBaseDescription("");
      await reloadBases();
      setSelectedId(created.id);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function removeBase(base:KnowledgeBase) {
    setBusy(true);
    try {
      await api.deleteKnowledgeBase(base.id);
      if(selectedId===base.id) setSelectedId("");
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function uploadFile(event:React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if(!file || !selectedId) return;
    setBusy(true);
    try {
      await api.uploadKnowledgeDocument(selectedId, file);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); event.target.value = ""; }
  }

  async function addDocument(event:React.FormEvent) {
    event.preventDefault();
    if(!selectedId || !documentName.trim() || !documentContent.trim()) return;
    setBusy(true);
    try {
      await api.addKnowledgeDocument(selectedId, {name:documentName.trim(), content:documentContent});
      setDocumentName(""); setDocumentContent("");
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function removeDocument(document:KnowledgeDocument) {
    setBusy(true);
    try {
      await api.deleteKnowledgeDocument(selectedId, document.id);
      await reloadDocuments(selectedId);
      await reloadBases();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function runSearch(event:React.FormEvent) {
    event.preventDefault();
    if(!selectedId || !query.trim()) return;
    setBusy(true);
    try {
      const result = await api.searchKnowledge(selectedId, query.trim());
      setHits(result.hits);
      setSearched(true);
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>新建知识库</h3>
      {canWrite
        ? <form className="stack" onSubmit={createBase}>
            <input className="field" value={baseName} onChange={e=>setBaseName(e.target.value)}
              placeholder="知识库名称，例如 运维手册" />
            <input className="field" value={baseDescription} onChange={e=>setBaseDescription(e.target.value)}
              placeholder="描述（可选）" />
            <button className="primary" type="submit" disabled={busy || !baseName.trim()}>创建知识库</button>
          </form>
        : <p className="muted">当前角色只读，创建知识库需要 developer。</p>}

      <h3>知识库</h3>
      {bases.map(base=><div key={base.id} className="row">
        <button className={`base-pick ${selectedId===base.id?"active":""}`} onClick={()=>setSelectedId(base.id)}>
          <b>{base.name}</b>
          <small className="muted">{base.chunk_count} 块 · {base.embedding_model}</small>
        </button>
        <button className="ghost" disabled={!canWrite || busy} onClick={()=>removeBase(base)}>删除</button>
      </div>)}
      {!bases.length && <p className="muted">{loading ? "加载中…" : "还没有知识库。"}</p>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{selected ? selected.name : "选择知识库"}</b>
          <small>检索单位是块（chunk），不是整篇文档</small>
        </div>
        <span>● {me?.role ?? "?"}</span>
      </div>
      <div className="panel-body">
        {selected
          ? <>
            <h3>导入文档</h3>
            {canWrite
              ? <form className="stack" onSubmit={addDocument}>
                  <input className="field" value={documentName} onChange={e=>setDocumentName(e.target.value)}
                    placeholder="文档名称" />
                  <textarea className="field" rows={6} value={documentContent} onChange={e=>setDocumentContent(e.target.value)}
                    placeholder="粘贴纯文本内容，服务端自动切块并向量化" />
                  <button className="primary" type="submit" disabled={busy || !documentName.trim() || !documentContent.trim()}>
                    导入文档
                  </button>
                </form>
              : <p className="muted">当前角色只读，导入文档需要 developer。</p>}
            {canWrite
              ? <div className="upload-box">
                  <label className="check">
                    <span>或上传文件</span>
                    <input type="file" accept=".txt,.md,.csv,.log,.html,.htm,.pdf"
                      onChange={uploadFile} disabled={busy || !selectedId} />
                  </label>
                  <small className="muted">
                    支持 .txt / .md / .csv / .log / .html / .pdf，单文件上限 5 MB；PDF 会抽取文本
                  </small>
                </div>
              : null}

            <h3>文档</h3>
            <table className="table">
              <thead><tr><th>名称</th><th>块数</th><th>时间</th><th></th></tr></thead>
              <tbody>
                {documents.map(item=><tr key={item.id}>
                  <td>{item.name}</td>
                  <td className="muted small">{item.chunk_count}</td>
                  <td className="muted small">{time(item.created_at)}</td>
                  <td className="actions">
                    <button className="ghost" disabled={!canWrite || busy} onClick={()=>removeDocument(item)}>删除</button>
                  </td>
                </tr>)}
              </tbody>
            </table>
            {!documents.length && <p className="muted">{loading ? "加载中…" : "该知识库还没有文档。"}</p>}

            <h3>检索</h3>
            <form className="inline-form" onSubmit={runSearch}>
              <input className="field" value={query} onChange={e=>setQuery(e.target.value)}
                placeholder="例如 预算超支怎么办" />
              <button className="ghost" type="submit" disabled={busy || !query.trim()}>搜索</button>
            </form>
            <small className="muted">
              默认按词面覆盖率排序（服务端可切余弦）；命中要求至少共享一个词面特征，同义改写不一定命中。
            </small>

            {hits.length>0 && <ul className="feed">
              {hits.map((hit,index)=><li key={`${hit.document}-${hit.seq}-${index}`}>
                <code>{hit.document} #{hit.seq}</code> <span className="muted small">score {hit.score}</span>
                <pre className="payload">{hit.text}</pre>
              </li>)}
            </ul>}
            {searched && !hits.length && <p className="muted">没有命中任何块。</p>}
          </>
          : <p className="muted">从左侧选择一个知识库，导入文档并检索。</p>}
      </div>
    </section>
  </div>;
}

const USAGE_DIMENSIONS = [
  { value: "agent", label: "按 Agent" },
  { value: "model", label: "按模型" },
  { value: "tool", label: "按工具" },
] as const;

const USAGE_BUCKETS = [
  { value: "day", label: "按天" },
  { value: "week", label: "按周" },
  { value: "month", label: "按月" },
] as const;

export function UsagePanel({onError}:{onError:(err:unknown)=>void}) {
  const [days,setDays]=useState(30);
  const [bucket,setBucket]=useState("day");
  const [dimension,setDimension]=useState("agent");
  const [overview,setOverview]=useState<UsageOverview|null>(null);
  const [timeline,setTimeline]=useState<UsageBucket[]>([]);
  const [breakdown,setBreakdown]=useState<UsageBreakdown[]>([]);
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);
  const chartRef=useRef<HTMLDivElement|null>(null);

  const reload = useCallback(async () => {
    setBusy(true);
    try {
      const [total,series,parts] = await Promise.all([
        api.usageOverview(days),
        api.usageTimeline(days,bucket),
        api.usageBreakdown(days,dimension),
      ]);
      setOverview(total);
      setTimeline(series);
      setBreakdown(parts);
    } catch(err) { onError(err); }
    finally { setLoading(false); setBusy(false); }
  },[days,bucket,dimension,onError]);

  useEffect(()=>{ reload(); },[reload]);

  const exportXlsx=useCallback(async()=>{
    setBusy(true);
    try{ await downloadUsageXlsx(days); }
    catch(err){ onError(err); }
    finally{ setBusy(false); }
  },[days,onError]);

  // 时间序列按时间正序，最新的在下面；默认滚到底，否则有数据的那天看不到
  useEffect(()=>{
    const node=chartRef.current;
    if(node) node.scrollTop=node.scrollHeight;
  },[timeline]);

  const maxRuns = Math.max(1, ...timeline.map(item=>item.runs));
  // 一年按天分桶会有三百多行，界面只画最近的一段
  const visible = timeline.length>60 ? timeline.slice(-60) : timeline;
  const dimensionLabel = USAGE_DIMENSIONS.find(item=>item.value===dimension)?.label ?? "分解";

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>统计窗口</h3>
      <div className="stack">
        <label className="muted" htmlFor="usage-days">时间范围</label>
        <select id="usage-days" className="field" value={days} onChange={e=>setDays(Number(e.target.value))}>
          <option value={7}>最近 7 天</option>
          <option value={30}>最近 30 天</option>
          <option value={90}>最近 90 天</option>
          <option value={365}>最近 365 天</option>
        </select>
        <label className="muted" htmlFor="usage-bucket">时间粒度</label>
        <select id="usage-bucket" className="field" value={bucket} onChange={e=>setBucket(e.target.value)}>
          {USAGE_BUCKETS.map(item=><option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
        <label className="muted" htmlFor="usage-dimension">分解维度</label>
        <select id="usage-dimension" className="field" value={dimension} onChange={e=>setDimension(e.target.value)}>
          {USAGE_DIMENSIONS.map(item=><option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </div>
      <p className="muted">
        口径是运行次数、字符数与 token。token 只统计模型**上报过**的运行，
        所以旁边标着覆盖范围——覆盖不满 100% 时，token 合计是下界，不是全部。
        金额还没做：那需要一张模型价格表。
      </p>
      <button className="ghost" onClick={reload} disabled={busy}>刷新</button>
      <button className="ghost" onClick={exportXlsx} disabled={busy}>导出 xlsx</button>
      <p className="muted small">
        导出的口径与上面完全一致，分五张表：概览 / 时间序列 / Agent / 模型 / 工具。
        token 列名带「仅已上报」，并附覆盖率——只看合计会以为窗口内总共只用了这些 token。
      </p>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>用量</b><small>最近 {days} 天</small></div>
        <span>● {loading ? "…" : "ok"}</span>
      </div>
      <div className="panel-body">
        {overview
          ? <>
            <div className="stat-grid">
              <div className="stat"><b>{overview.runs}</b><small>运行次数</small></div>
              <div className="stat"><b>{overview.succeeded}</b><small>成功</small></div>
              <div className="stat"><b className={overview.failed?"no":""}>{overview.failed}</b><small>失败</small></div>
              <div className="stat"><b>{overview.tool_calls}</b><small>工具调用</small></div>
              <div className="stat"><b>{overview.prompt_tokens}</b><small>输入 token</small></div>
              <div className="stat"><b>{overview.completion_tokens}</b><small>输出 token</small></div>
              <div className="stat"><b>{(overview.avg_duration_ms/1000).toFixed(1)}s</b><small>平均耗时</small></div>
              <div className="stat"><b>{overview.agents}</b><small>活跃 Agent</small></div>
            </div>
            <small className="muted">
              输出 {overview.answer_chars} 字符 · 输入 {overview.prompt_chars} 字符 ·
              token 由 {overview.runs_with_usage}/{overview.runs} 次运行上报
              {overview.runs_with_usage && overview.runs_with_usage < overview.runs
                ? "（未上报的部分不计入，合计是下界）" : ""} ·
              覆盖 {overview.models} 个模型 / {overview.tools} 个工具 ·
              日配额 {overview.daily_run_quota || "不限"} 次
            </small>

            <h3>时间序列</h3>
            <div className="bar-chart" ref={chartRef}>
              {visible.map(item=><div key={item.key} className="bar-row">
                <span className="bar-label">{item.key}</span>
                <progress className="bar-fill" value={item.runs} max={maxRuns}/>
                <span className="bar-value">{item.runs}</span>
              </div>)}
            </div>
            {!visible.length && <p className="muted">窗口内没有运行记录。</p>}

            <h3>{dimensionLabel}</h3>
            <table className="table">
              <thead><tr><th>名称</th><th>运行</th><th>工具调用</th><th>token</th><th>错误</th><th>平均耗时</th></tr></thead>
              <tbody>
                {breakdown.map(item=><tr key={item.key}>
                  <td>
                    {item.label}
                    {dimension==="agent" && <small className="muted"> · {item.key.slice(0,8)}</small>}
                  </td>
                  <td>{item.runs}</td>
                  <td>{item.tool_calls}</td>
                  <td>
                    {item.runs_with_usage
                      ? item.prompt_tokens + item.completion_tokens
                      : <span className="muted">—</span>}
                    {item.runs_with_usage && item.runs_with_usage < item.runs
                      && <small className="muted"> ({item.runs_with_usage}/{item.runs})</small>}
                  </td>
                  <td className={item.errors?"no":"muted"}>{item.errors}</td>
                  <td className="muted small">{(item.avg_duration_ms/1000).toFixed(1)}s</td>
                </tr>)}
              </tbody>
            </table>
            {!breakdown.length && <p className="muted">窗口内没有可分解的记录。</p>}
          </>
          : <p className="muted">{loading ? "加载中…" : "没有用量数据。"}</p>}
      </div>
    </section>
  </div>;
}

function fileSize(bytes:number):string {
  if(bytes<1024) return `${bytes} B`;
  if(bytes<1024*1024) return `${(bytes/1024).toFixed(1)} KB`;
  return `${(bytes/1024/1024).toFixed(1)} MB`;
}

export function ArtifactPanel({onError}:{onError:(err:unknown)=>void}) {
  const [items,setItems]=useState<Artifact[]>([]);
  const [total,setTotal]=useState(0);
  const [toolName,setToolName]=useState("");
  const [runId,setRunId]=useState("");
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);
  const [copied,setCopied]=useState("");

  const reload=useCallback(async()=>{
    setBusy(true);
    try{
      const page=await api.artifacts({
        tool_name:toolName.trim()||undefined,
        run_id:runId.trim()||undefined,
        limit:100,
      });
      setItems(page.items);
      setTotal(page.total);
    }catch(err){onError(err);}
    finally{setLoading(false);setBusy(false);}
  },[toolName,runId,onError]);

  useEffect(()=>{reload();},[reload]);

  async function download(item:Artifact){
    try{await downloadArtifact(item.id,item.path.split("/").pop() ?? item.path);}
    catch(err){onError(err);}
  }

  /** 复制产物 id：它就是输入挂载参数（file_id）要填的值。 */
  async function copyId(item:Artifact){
    try{
      if(!navigator.clipboard) throw new Error("当前环境不支持剪贴板");
      await navigator.clipboard.writeText(item.id);
      setCopied(item.id);
      setTimeout(()=>setCopied(current=>current===item.id?"":current),1500);
    }catch(err){onError(err);}
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>筛选</h3>
      <div className="stack">
        <label className="muted" htmlFor="artifact-tool">工具名</label>
        <input id="artifact-tool" className="field" value={toolName}
          placeholder="留空表示全部" onChange={e=>setToolName(e.target.value)}/>
        <label className="muted" htmlFor="artifact-run">运行 ID</label>
        <input id="artifact-run" className="field" value={runId}
          placeholder="留空表示全部" onChange={e=>setRunId(e.target.value)}/>
      </div>
      <p className="muted">
        产物来自隔离执行器。想把它喂给下一次执行，就复制这里的 id，
        填进工具声明的输入参数（<code>config.inputs</code> 里的 <code>argument</code>）。
      </p>
      <button className="ghost" onClick={reload} disabled={busy}>刷新</button>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>产物</b><small>共 {total} 个</small></div>
        <span>● {loading ? "…" : "ok"}</span>
      </div>
      <div className="panel-body">
        <table className="table">
          <thead><tr>
            <th>路径</th><th>工具</th><th>大小</th><th>生成时间</th><th>产物 ID</th><th>操作</th>
          </tr></thead>
          <tbody>
            {items.map(item=><tr key={item.id}>
              <td>{item.path}</td>
              <td className="muted">{item.tool_name}</td>
              <td className="muted">{fileSize(item.size_bytes)}</td>
              <td className="muted small">{time(item.created_at)}</td>
              <td><code className="artifact-id" title={item.id}>{item.id.slice(0,8)}</code></td>
              <td>
                <div className="actions">
                  <button className="ghost" onClick={()=>download(item)}>下载</button>
                  <button className="ghost" onClick={()=>copyId(item)}>
                    {copied===item.id ? "已复制" : "复制 ID"}
                  </button>
                </div>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!items.length && <p className="muted">{loading ? "加载中…" : "还没有产物。"}</p>}
      </div>
    </section>
  </div>;
}

const SEARCH_KIND_LABEL:Record<string,string> = {
 message:"消息", conversation:"会话", agent:"Agent", tool:"工具",
 knowledge_document:"文档", knowledge_base:"知识库",
};

const SEARCH_SCOPES = [
 ["all","全部"],["messages","消息"],["conversations","会话"],
 ["agents","Agent"],["tools","工具"],["knowledge","知识库"],
] as const;

/** 把命中处标出来。只标第一处——够用，也不怕正文里有多个同样的词。 */
function highlight(text:string, query:string){
 if(!query || !text) return text;
 const index=text.toLowerCase().indexOf(query.toLowerCase());
 if(index<0) return text;
 return <>
  {text.slice(0,index)}
  <mark>{text.slice(index,index+query.length)}</mark>
  {text.slice(index+query.length)}
 </>;
}

export function SearchPanel({onNavigate,onError}:{onNavigate:(hit:SearchHit)=>void;onError:(err:unknown)=>void}){
 const [query,setQuery]=useState("");
 const [scope,setScope]=useState("all");
 const [result,setResult]=useState<SearchResponse|null>(null);
 const [busy,setBusy]=useState(false);

 async function run(event?:React.FormEvent){
  event?.preventDefault();
  const q=query.trim();
  if(!q) return;
  setBusy(true);
  try{ setResult(await api.search(q,scope)); }
  catch(err){onError(err);}
  finally{setBusy(false);}
 }

 return <div className="layout panel-layout">
  <section className="sessions">
   <h3>检索</h3>
   <form className="stack" onSubmit={run}>
    <input className="field" value={query} onChange={e=>setQuery(e.target.value)}
     placeholder="会话、消息、工具、文档里找…" />
    <select className="field" value={scope} onChange={e=>setScope(e.target.value)}>
     {SEARCH_SCOPES.map(([value,label])=><option key={value} value={value}>{label}</option>)}
    </select>
    <button className="primary" type="submit" disabled={busy || !query.trim()}>搜索</button>
   </form>
   <p className="muted">
    关键词子串匹配，不是语义检索：搜「报错」找不到「exception」。
    只搜本租户的数据。
   </p>
  </section>

  <section className="chat">
   <div className="chat-head">
    <div>
     <b>搜索结果</b>
     <small>{result ? `${result.total} 条${result.truncated ? "（还有更多）" : ""}` : "输入关键词开始"}</small>
    </div>
   </div>
   <div className="panel-body">
    {result?.hits.map(hit=><button key={`${hit.kind}:${hit.id}`} className="hit" onClick={()=>onNavigate(hit)}>
     <span className="hit-kind">{SEARCH_KIND_LABEL[hit.kind] ?? hit.kind}</span>
     <b>{hit.title}</b>
     {hit.snippet && <p>{highlight(hit.snippet, result.query)}</p>}
     <small className="muted">{hit.created_at ? time(hit.created_at) : ""}</small>
    </button>)}
    {result && !result.hits.length && <p className="muted">没有命中。</p>}
    {!result && <p className="muted">还没有搜索过。</p>}
   </div>
  </section>
 </div>;
}

const AGENT_FIELD_LABEL:Record<string,string> = {
 name:"名称",
 description:"描述",
 system_prompt:"提示词",
 model:"模型",
 skill_names:"技能",
};

/**
 * Agent 管理：改配置 + 看版本历史 + 回滚。
 *
 * 回滚会覆盖当前配置，所以按钮前先确认——这一步不能省。
 */
export function AgentsPanel({agents,me,onUpdated,onError}:{
 agents:Agent[];
 me:Me|null;
 onUpdated:(updated:Agent)=>void;
 onError:(err:unknown)=>void;
}){
 const [selectedId,setSelectedId]=useState(agents[0]?.id ?? "");
 const [draft,setDraft]=useState<{name:string;description:string;system_prompt:string;model:string;skills:string[]}|null>(null);
 const [skills,setSkills]=useState<Skill[]>([]);
 const [skillsLoaded,setSkillsLoaded]=useState(false);
 const [versions,setVersions]=useState<AgentVersion[]>([]);
 const [label,setLabel]=useState("");
 const [busy,setBusy]=useState(false);
 const [loading,setLoading]=useState(true);

 const selected=agents.find(item=>item.id===selectedId) ?? null;
 // 改 Agent 要 write:agents（与后端一致）；viewer 只看。
 const canWrite=me?.permissions.includes("write:agents") ?? false;
 // Agent 还挂着、但技能清单里没有的名字：技能被删了，或者超出了本次拉取上限。
 // 清单没加载完之前不算——否则加载中的空清单会把每个技能都标成「已失效」。
 const knownSkills=new Set(skills.map(item=>item.name));
 const missingSkills=skillsLoaded?(draft?.skills??[]).filter(name=>!knownSkills.has(name)):[];

 // 技能清单：选择器只能从「已存在的技能」里挑。
 // 以前这里是逗号分隔的自由文本，用户只能靠猜名字填，
 // 填错就是保存时一个 422。
 useEffect(()=>{
  api.skills()
   .then(page=>{ setSkills(page.items); setSkillsLoaded(true); })
   .catch(onError);
 },[onError]);

 // 换 Agent 时把表单重置成它的当前配置。
 // 依赖只放 selectedId：改了表单内容不该被自己重置掉。
 useEffect(()=>{
  if(!selected) return;
  setDraft({
   name:selected.name,
   description:selected.description ?? "",
   system_prompt:selected.system_prompt,
   model:selected.model,
   skills:[...(selected.skill_names ?? [])],
  });
 },[selected?.id]);

 const loadVersions=useCallback(async(id:string)=>{
  try{ setVersions(await api.agentVersions(id)); }
  catch(err){ onError(err); }
 },[onError]);

 useEffect(()=>{
  if(!selectedId) return;
  setLoading(true);
  void loadVersions(selectedId).finally(()=>setLoading(false));
 },[selectedId,loadVersions]);

 async function save(event:React.FormEvent){
  event.preventDefault();
  if(!selected||!draft) return;
  setBusy(true);
  try{
   const updated=await api.updateAgent(selected.id,{
    name:draft.name.trim(),
    // 描述留空就是清空：后端允许显式传 null。
    description:draft.description.trim()?draft.description:null,
    system_prompt:draft.system_prompt,
    model:draft.model.trim(),
    skill_names:draft.skills,
   });
   onUpdated(updated);
   await loadVersions(selected.id);
  }catch(err){ onError(err); }
  finally{ setBusy(false); }
 }

 async function snapshot(){
  if(!selected) return;
  setBusy(true);
  try{
   await api.createAgentVersion(selected.id,label.trim()||undefined);
   setLabel("");
   await loadVersions(selected.id);
  }catch(err){ onError(err); }
  finally{ setBusy(false); }
 }

 async function restore(version:AgentVersion){
  if(!selected) return;
  // 回滚会覆盖当前配置：必须先确认。
  if(!confirm(`回滚到 v${version.version}？当前配置会被这一版覆盖。`)) return;
  setBusy(true);
  try{
   const result=await api.restoreAgentVersion(selected.id,version.id);
   onUpdated(result.agent);
   setDraft({
    name:result.agent.name,
    description:result.agent.description ?? "",
    system_prompt:result.agent.system_prompt,
    model:result.agent.model,
    skills:[...(result.agent.skill_names ?? [])],
   });
   await loadVersions(selected.id);
  }catch(err){ onError(err); }
  finally{ setBusy(false); }
 }

 return <div className="layout panel-layout">
  <section className="sessions">
   <h3>Agent</h3>
   <select className="field" value={selectedId} onChange={e=>setSelectedId(e.target.value)}>
    {agents.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
   </select>
   {!agents.length&&<p className="muted">还没有 Agent。左侧栏的 ＋ 可以新建。</p>}
   <p className="muted">
    每次保存都会自动存一版，改坏了可以从下面回滚。
    回滚**只改 Agent 自己的字段**——工具授权不在里面，工具授权归策略规则管。
   </p>
   <h3>版本历史</h3>
   <ul className="feed">
    {versions.map(item=><li key={item.id}>
     <div className="row">
      <b>v{item.version}</b>
      <span className="muted small">{item.source==="manual"?"手动":"自动"}</span>
      {item.is_current&&<span className="ok small">当前</span>}
     </div>
     <small className="muted">
      {item.changed.length?item.changed.map(field=>AGENT_FIELD_LABEL[field]??field).join("、"):"初始状态"}
      {item.label?` · ${item.label}`:""}
     </small>
     <small className="muted"> · {time(item.created_at)}</small>
     {canWrite&&!item.is_current&&<button className="ghost" disabled={busy} onClick={()=>restore(item)}>恢复</button>}
    </li>)}
   </ul>
   {!versions.length&&<p className="muted">{loading?"加载中…":"还没有版本记录。"}</p>}
  </section>

  <section className="chat">
   <div className="chat-head">
    <div><b>{selected?.name??"未选择"}</b><small>{selected?.model??""}</small></div>
    <span>● {loading?"…":"ok"}</span>
   </div>
   <div className="panel-body">
    {draft&&selected
     ? canWrite
      ? <form className="stack" onSubmit={save}>
      <label className="muted" htmlFor="agent-name">名称</label>
      <input id="agent-name" className="field" value={draft.name}
       onChange={e=>setDraft({...draft,name:e.target.value})}/>
      <label className="muted" htmlFor="agent-desc">描述</label>
      <input id="agent-desc" className="field" value={draft.description}
       onChange={e=>setDraft({...draft,description:e.target.value})}/>
      <label className="muted" htmlFor="agent-model">模型</label>
      <input id="agent-model" className="field" value={draft.model}
       onChange={e=>setDraft({...draft,model:e.target.value})}/>
      <label className="muted" htmlFor="agent-prompt">系统提示词</label>
      <textarea id="agent-prompt" className="field mono" rows={8} spellCheck={false} value={draft.system_prompt}
       onChange={e=>setDraft({...draft,system_prompt:e.target.value})}/>
      <label className="muted" htmlFor="agent-skills">技能</label>
      <div id="agent-skills" className="skill-picker">
       {skills.map(item=>{
        const on=draft.skills.includes(item.name);
        return <label key={item.id} className="check">
         <input type="checkbox" checked={on}
          onChange={e=>setDraft({...draft,skills:e.target.checked
           ?[...draft.skills,item.name]
           :draft.skills.filter(name=>name!==item.name)})}/>
         <span>{item.name}{!item.enabled&&<em className="muted">（停用）</em>}</span>
        </label>;
       })}
       {missingSkills.map(name=><label key={name} className="check">
        <input type="checkbox" checked
         onChange={e=>setDraft({...draft,skills:e.target.checked
          ?[...draft.skills,name]
          :draft.skills.filter(item=>item!==name)})}/>
        <span className="no">{name}（已失效）</span>
       </label>)}
       {skillsLoaded&&!skills.length&&!missingSkills.length&&
        <small className="muted">还没有技能。先到「技能」视图建一个。</small>}
      </div>
      <small className="muted">
       技能按名称引用，只能从已有技能里勾选。标红的表示 Agent 里还挂着这个名字，
       但技能已经不存在了——保存前请先取消它的勾选。
      </small>
      <button className="primary" type="submit" disabled={busy||!draft.name.trim()||!draft.model.trim()}>
       {busy?"处理中…":"保存"}
      </button>
     </form>
     : <p className="muted">当前角色只读，改 Agent 需要 developer。</p>
     : <p className="muted">先选一个 Agent。</p>}

    {canWrite&&<>
     <h3>手动存档</h3>
     <div className="inline-form">
      <input className="field" value={label} onChange={e=>setLabel(e.target.value)}
       placeholder="标签，例如 上线前"/>
      <button className="ghost" disabled={busy} onClick={snapshot}>存一版</button>
     </div>
     <small className="muted">
      自动版本留最近 50 条，手动版本留 100 条；回滚不会新增版本。
     </small>
    </>}
   </div>
  </section>
 </div>;
}

const SKILL_NAME_HINT="小写字母开头，可用小写字母、数字、. - _，2–64 个字符";

type SkillDraft={name:string;description:string;instructions:string};

/**
 * 技能管理：建、改、启停、删，外加「谁在用它」。
 *
 * **技能名建完就不能改**：Agent 按名字引用技能，改名等于让所有引用断链，
 * 而断链在运行时是「静默跳过」——Agent 照样跑，只是不再带这段指令。
 * 宁可让名字不可改，也不要制造一个用户察觉不到的降级。
 *
 * **有引用时不给删**：删除按钮禁用并列出引用者。真正要删，先去 Agent 里摘引用。
 */
export function SkillsPanel({me,onError}:{
 me:Me|null;
 onError:(err:unknown)=>void;
}){
 const [items,setItems]=useState<Skill[]>([]);
 const [selectedId,setSelectedId]=useState("");
 const [references,setReferences]=useState<{id:string;name:string}[]>([]);
 const [creating,setCreating]=useState(false);
 const [draft,setDraft]=useState<SkillDraft|null>(null);
 const [busy,setBusy]=useState(false);
 const [loading,setLoading]=useState(true);

 // 改技能需要 write:skills（与后端一致）；viewer 只看。
 const canWrite=me?.permissions.includes("write:skills") ?? false;
 const selected=items.find(item=>item.id===selectedId) ?? null;

 const load=useCallback(async()=>{
  try{
   const page=await api.skills();
   setItems(page.items);
   setSelectedId(current=>current||page.items[0]?.id||"");
  }catch(err){ onError(err); }
  finally{ setLoading(false); }
 },[onError]);

 useEffect(()=>{ void load(); },[load]);

 // 选中谁就看谁的引用。列表变化时也要跟着刷新——刚删掉一个技能，
 // 引用数会变。
 useEffect(()=>{
  if(!selectedId){ setReferences([]); return; }
  let cancelled=false;
  api.skillReferences(selectedId)
   .then(result=>{ if(!cancelled) setReferences(result.agents); })
   .catch(err=>{ if(!cancelled) onError(err); });
  return ()=>{ cancelled=true; };
 },[selectedId,items,onError]);

 // 切到某个技能就把编辑框填上它的内容。
 // 依赖只放 selected?.id：自己改表单内容不该被重置掉。
 useEffect(()=>{
  if(!selected) return;
  setDraft({name:selected.name,description:selected.description,instructions:selected.instructions});
  setCreating(false);
 },[selected?.id]);

 function patchDraft(patch:Partial<SkillDraft>){
  setDraft(current=>current?{...current,...patch}:current);
 }

 function startCreate(){
  setSelectedId("");
  setReferences([]);
  setCreating(true);
  setDraft({name:"",description:"",instructions:""});
 }

 async function save(event:React.FormEvent){
  event.preventDefault();
  if(!draft) return;
  setBusy(true);
  try{
   if(creating){
    const created=await api.createSkill({
     name:draft.name.trim(),
     description:draft.description.trim(),
     instructions:draft.instructions,
    });
    await load();
    setSelectedId(created.id);
    setCreating(false);
   }else if(selected){
    await api.updateSkill(selected.id,{
     description:draft.description.trim(),
     instructions:draft.instructions,
    });
    await load();
   }
  }catch(err){ onError(err); }
  finally{ setBusy(false); }
 }

 async function toggle(){
  if(!selected) return;
  setBusy(true);
  try{
   await api.updateSkill(selected.id,{enabled:!selected.enabled});
   await load();
  }catch(err){ onError(err); }
  finally{ setBusy(false); }
 }

 async function remove(){
  if(!selected) return;
  if(!confirm(`删除技能「${selected.name}」？此操作不可撤销。`)) return;
  setBusy(true);
  try{
   await api.deleteSkill(selected.id);
   setSelectedId("");
   setReferences([]);
   await load();
  }catch(err){ onError(err); }
  finally{ setBusy(false); }
 }

 return <div className="layout panel-layout">
  <section className="sessions">
   <h3>技能</h3>
   {canWrite&&<button className="ghost" onClick={startCreate}>＋ 新建技能</button>}
   <ul className="feed">
    {items.map(item=><li key={item.id}>
     <button className={`base-pick ${item.id===selectedId?"active":""}`}
      onClick={()=>{ setSelectedId(item.id); setCreating(false); }}>
      <b>{item.name}</b>
      <small>{item.enabled?"启用":"停用"}</small>
     </button>
    </li>)}
   </ul>
   {!items.length&&!loading&&<p className="muted">还没有技能。Agent 的「技能」只能选这里已有的技能。</p>}
  </section>

  <section className="chat">
   <div className="chat-head">
    <div>
     <b>{creating?"新建技能":selected?.name??"未选择"}</b>
     <small>{selected?`创建于 ${time(selected.created_at)}`:"技能是一段被命名的行为约定，会并进 system prompt"}</small>
    </div>
    <span>● {creating?"":selected?(selected.enabled?"启用":"停用"):"—"}</span>
   </div>

   <div className="panel-body">
    {!canWrite
     ? <p className="muted">当前角色只读，改技能需要 admin。</p>
     : draft
      ? <form className="stack" onSubmit={save}>
       {creating
        ? <>
         <label className="muted" htmlFor="skill-name">名称</label>
         <input id="skill-name" className="field mono" value={draft.name}
          onChange={e=>patchDraft({name:e.target.value})} placeholder="例如 polite"/>
         <small className="muted">{SKILL_NAME_HINT}。建完不能改——改名会让引用它的 Agent 断链。</small>
        </>
        : <>
         <label className="muted">名称</label>
         <div className="field mono readonly">{selected?.name}</div>
         <small className="muted">名称创建后不可改：改名会让引用它的 Agent 断链，而断链在运行时是静默的。</small>
        </>}
       <label className="muted" htmlFor="skill-desc">描述</label>
       <input id="skill-desc" className="field" value={draft.description}
        onChange={e=>patchDraft({description:e.target.value})}/>
       <label className="muted" htmlFor="skill-instructions">指令</label>
       <textarea id="skill-instructions" className="field mono" rows={8} spellCheck={false}
        value={draft.instructions}
        onChange={e=>patchDraft({instructions:e.target.value})}/>
       <small className="muted">
        这段文字会作为「## Skill: 名称」并进 system prompt，因此占用上下文预算；
        超出预算的部分会被截断。停用的技能运行时会被跳过（不是报错）。
       </small>
       <button className="primary" type="submit"
        disabled={busy||!draft.instructions.trim()||(creating&&!draft.name.trim())}>
        {busy?"处理中…":creating?"创建":"保存"}
       </button>
      </form>
      : <p className="muted">先在左边选一个技能，或新建一个。</p>}

    {selected&&<>
     <h3>引用</h3>
     {references.length
      ? <>
        <p className="muted">被 {references.length} 个 Agent 引用：</p>
        <ul className="feed">{references.map(item=><li key={item.id}>{item.name}</li>)}</ul>
        <small className="muted">
         引用还在时不能删除——服务端会拒绝，并把这些 Agent 列出来。
         要删，先去「Agent」视图把引用摘掉。
        </small>
       </>
      : <p className="muted">还没有 Agent 引用它。</p>}

     {canWrite&&<>
      <h3>操作</h3>
      <div className="actions">
       <button className="ghost" disabled={busy} onClick={toggle}>{selected.enabled?"停用":"启用"}</button>
       <button className="ghost" disabled={busy||references.length>0} onClick={remove}>删除</button>
      </div>
      {references.length>0&&<small className="muted no">
       删除按钮不可用：还有 {references.length} 个 Agent 在用这个技能。
      </small>}
     </>}
    </>}
   </div>
  </section>
 </div>;
}

const SLASH_CATEGORY_LABEL:Record<string,string>={core:"常用",session:"会话",system:"系统"};

/**
 * 斜杠命令菜单：输入框上方列出匹配的命令。
 *
 * 菜单项用 `onMouseDown` + `preventDefault` 拿点击——用 `onClick` 的话
 * textarea 会先失焦，菜单在点击生效前就消失了。
 */
export function SlashMenu({commands,activeIndex,onPick}:{
 commands:SlashCommand[];
 activeIndex:number;
 onPick:(command:SlashCommand)=>void;
}){
 if(!commands.length) return null;
 return <div className="slash-menu">
  {commands.map((item,index)=>
   <button key={item.name} className={`slash-item ${index===activeIndex?"active":""}`}
    onMouseDown={event=>{ event.preventDefault(); onPick(item); }}>
    <b>{item.command}</b>
    <span>{item.description}</span>
    <em>{SLASH_CATEGORY_LABEL[item.category]??item.category}</em>
   </button>)}
 </div>;
}

/** 把命令目录排成一份能直接看的清单。 */
export function slashHelpText(commands:SlashCommand[]):string{
 if(!commands.length) return "（命令目录为空）";
 const width=Math.max(...commands.map(item=>item.usage.length));
 return commands
  .map(item=>`${item.usage.padEnd(width)}  ${item.description}${item.action==="server"?"（服务端）":""}`)
  .join("\n");
}

const AUDIT_PAGE_SIZE=50;

/**
 * 审计视图：链校验 + 筛选 + 分页。
 *
 * **链校验摆在最显眼的地方**：审计日志是只追加的哈希链，
 * 「记录有没有被改过或删过」是合规上最要紧的一条信息，
 * 不能只藏在 API 里等人自己去找。
 */
export function AuditPanel({onError}:{onError:(err:unknown)=>void}){
 const [actions,setActions]=useState<string[]>([]);
 const [action,setAction]=useState("");
 const [resource,setResource]=useState("");
 const [actor,setActor]=useState("");
 const [runId,setRunId]=useState("");
 const [page,setPage]=useState(0);
 const [items,setItems]=useState<AuditLog[]>([]);
 const [total,setTotal]=useState(0);
 const [report,setReport]=useState<AuditVerify|null>(null);
 const [busy,setBusy]=useState(false);
 const [loading,setLoading]=useState(true);

 const load=useCallback(async(offset:number,filter:{action:string;resource:string;actor:string;runId:string})=>{
  setBusy(true);
  try{
   const result=await api.auditQuery({
    action:filter.action.trim()||undefined,
    resource:filter.resource.trim()||undefined,
    actor:filter.actor.trim()||undefined,
    run_id:filter.runId.trim()||undefined,
    limit:AUDIT_PAGE_SIZE,
    offset,
   });
   setItems(result.items);
   setTotal(result.total);
   setPage(offset);
  }catch(err){ onError(err); }
  finally{ setBusy(false); setLoading(false); }
 },[onError]);

 const verify=useCallback(async()=>{
  try{ setReport(await api.auditVerify()); }
  catch(err){ onError(err); }
 },[onError]);

 useEffect(()=>{
  api.auditActions().then(setActions).catch(()=>setActions([]));
  verify();
  load(0,{action:"",resource:"",actor:"",runId:""});
 },[load,verify]);

 function search(event:React.FormEvent){
  event.preventDefault();
  load(0,{action,resource,actor,runId});
 }

 function clear(){
  setAction(""); setResource(""); setActor(""); setRunId("");
  load(0,{action:"",resource:"",actor:"",runId:""});
 }

 const pages=Math.max(1,Math.ceil(total/AUDIT_PAGE_SIZE));
 const atLast=page+AUDIT_PAGE_SIZE>=total;

 return <div className="layout panel-layout">
  <section className="sessions">
   <h3>哈希链校验</h3>
   {report
    ? <div className={report.valid?"":"no"}>
     <b>{report.valid?"链完整":"链已断裂"}</b>
     <small className="muted">
      已校验 {report.checked} 条
      {report.legacy?` · 历史未链接 ${report.legacy} 条`:""}
     </small>
     {report.broken_at!==null&&<small className="muted"> · 断在第 {report.broken_at} 条</small>}
     {report.reason&&<p className="muted">{report.reason}</p>}
    </div>
    : <p className="muted">{loading?"校验中…":"没有校验结果。"}</p>}
   <button className="ghost" onClick={verify} disabled={busy}>重新校验</button>
   <p className="muted">
    审计日志只追加、不可改写；链校验能发现**局部**的改动与删除。
    它不是防重写：拿到完整数据库写权限的人可以重算整条链。
   </p>

   <h3>筛选</h3>
   <form className="stack" onSubmit={search}>
    <label className="muted" htmlFor="audit-action">动作</label>
    <input id="audit-action" className="field" list="audit-action-list" value={action}
     onChange={e=>setAction(e.target.value)} placeholder="前缀，例如 tool." />
    <datalist id="audit-action-list">
     {actions.map(item=><option key={item} value={item}/>)}
    </datalist>
    <label className="muted" htmlFor="audit-resource">资源</label>
    <input id="audit-resource" className="field" value={resource}
     onChange={e=>setResource(e.target.value)} placeholder="前缀，例如 tool:echo" />
    <label className="muted" htmlFor="audit-actor">操作者</label>
    <input id="audit-actor" className="field" value={actor}
     onChange={e=>setActor(e.target.value)} placeholder="前缀，例如 key:" />
    <label className="muted" htmlFor="audit-run">运行 ID</label>
    <input id="audit-run" className="field" value={runId}
     onChange={e=>setRunId(e.target.value)} placeholder="精确匹配" />
    <button className="primary" type="submit" disabled={busy}>查询</button>
    <button className="ghost" type="button" onClick={clear} disabled={busy}>清空</button>
   </form>
   <small className="muted">
    动作 / 资源 / 操作者都是**前缀匹配**；通配符已被转义，搜 % 不会列出全部。
   </small>
  </section>

  <section className="chat">
   <div className="chat-head">
    <div><b>审计日志</b><small>{total} 条记录</small></div>
    <span>● {loading?"…":"ok"}</span>
   </div>
   <div className="panel-body">
    <table className="table">
     <thead><tr>
      <th>时间</th><th>动作</th><th>决策</th><th>资源</th><th>操作者</th><th>运行</th><th>详情</th>
     </tr></thead>
     <tbody>
      {items.map(item=><tr key={item.id}>
       <td className="muted small">{time(item.created_at)}</td>
       <td><code>{item.action}</code></td>
       <td><Decision decision={item.decision}/></td>
       <td>{item.resource}</td>
       <td className="muted small">{item.actor}</td>
       <td className="muted small">{item.run_id?item.run_id.slice(0,8):"—"}</td>
       <td className="muted small">{item.detail?JSON.stringify(item.detail):"—"}</td>
      </tr>)}
     </tbody>
    </table>
    {!items.length&&<p className="muted">{loading?"加载中…":"没有符合条件的审计记录。"}</p>}

    <div className="inline-form">
     <button className="ghost" disabled={busy||page===0}
      onClick={()=>load(Math.max(0,page-AUDIT_PAGE_SIZE),{action,resource,actor,runId})}>上一页</button>
     <small className="muted">第 {Math.floor(page/AUDIT_PAGE_SIZE)+1} / {pages} 页</small>
     <button className="ghost" disabled={busy||atLast}
      onClick={()=>load(page+AUDIT_PAGE_SIZE,{action,resource,actor,runId})}>下一页</button>
    </div>
   </div>
  </section>
 </div>;
}
