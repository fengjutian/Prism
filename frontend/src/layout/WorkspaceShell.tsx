import {usePreferences} from "../preferences/Preferences";
import type {ReactNode} from "react";
import type {Agent,Me} from "../types";
import "./workspace.css";
import {PreferenceControls} from "../preferences/PreferenceControls";

const navigation = [
  {label:"工作区", items:[
    {id:"chat", label:"对话", title:"对话"},
    {id:"search", label:"搜索", title:"工作区搜索"},
    {id:"knowledge", label:"知识库", title:"知识库"},
    {id:"skills", label:"技能", title:"技能"},
    {id:"memory", label:"记忆", title:"长期记忆"},
    {id:"artifacts", label:"产物", title:"产物"},
  ]},
  {label:"管理", items:[
    {id:"tools", label:"工具", title:"工具与策略"},
    {id:"runs", label:"运行", title:"运行与审计"},
    {id:"cron", label:"定时", title:"定时任务"},
    {id:"approvals", label:"审批", title:"人工审批"},
    {id:"usage", label:"用量", title:"用量"},
    {id:"org", label:"组织", title:"组织与成员"},
  ]},
] as const;

export type View = (typeof navigation)[number]["items"][number]["id"];

interface WorkspaceProps {
  view: View;
  agents: Agent[];
  activeAgent: Agent | null;
  me: Me | null;
  onNavigate: (view: View) => void;
  onAgentSelect: (agent: Agent) => void;
  onAgentCreate: () => void;
  onSignOut: () => void;
  action?: ReactNode;
  children: ReactNode;
}

export function WorkspaceShell({
  view, agents, activeAgent, me, onNavigate, onAgentSelect, onAgentCreate, onSignOut,
  action, children,
}: WorkspaceProps) {
  const {t}=usePreferences();
  const page = navigation.flatMap(group=>[...group.items]).find(item=>item.id===view);
  const title = view==="chat" ? activeAgent?.name ?? page?.title : page?.title;

  return <div className="shell workspace">
    <aside className="sidebar">
      <div className="brand"><b aria-hidden="true">A</b><strong>Agent Platform</strong></div>
      <nav className="nav workspace-nav" aria-label={t("工作区导航")}>
        {navigation.map(group=><div className="nav-group" key={group.label}>
          <div className="nav-label">{t(group.label)}</div>
          {group.items.map(item=><button key={item.id} type="button"
            aria-current={view===item.id ? "page" : undefined}
            onClick={()=>onNavigate(item.id)}>{t(item.label)}</button>)}
        </div>)}
      </nav>
      {view==="chat"&&<section className="agent-list" aria-label="Agent">
        <div className="label">Agent <button type="button" onClick={onAgentCreate}
          aria-label={t("新建 Agent")}>＋</button></div>
        {agents.map(agent=><button type="button" key={agent.id}
          className={`agent ${activeAgent?.id===agent.id?"active":""}`}
          aria-pressed={activeAgent?.id===agent.id}
          onClick={()=>onAgentSelect(agent)}>
          <i aria-hidden="true">{agent.name[0]?.toUpperCase()}</i>
          <span><strong>{agent.name}</strong><small>{agent.model}</small></span>
        </button>)}
        {!agents.length&&<p className="muted">{t("还没有 Agent")}</p>}
      </section>}
      <footer>
        <PreferenceControls/>
        <span className="role-badge">{me ? `${me.role} · ${me.name}` : "—"}</span>
        <button type="button" className="link" onClick={onSignOut}>{t("切换 API Key")}</button>
      </footer>
    </aside>
    <main className="workspace-main">
      <header className="workspace-header">
        <h1>{title && (view==="chat" && activeAgent ? title : t(title))}</h1>
        {action}
      </header>
      {children}
    </main>
  </div>;
}
