import {useEffect,useState} from "react";
import {NavLink, useLocation, useNavigate} from "react-router-dom";
import {Button, Drawer, Dropdown, Grid, Input, Menu, Modal, Spin} from "../shared/ui/kit";
import {DiceAvatar} from "../shared/ui/DiceAvatar";
import {AgentAvatar} from "../shared/ui/AgentAvatar";
import type {MenuItem} from "../shared/ui/kit";
import {ChevronLeft, ChevronRight, Ellipsis, Menu as MenuIcon, Plus, Search, Server} from "lucide-react";
import type {ReactNode} from "react";
import {usePreferences} from "../preferences/Preferences";
import {navigation, navItems, settingsItem, titleFor, viewPath} from "../routes/navigation";
import {useActiveAgent, useAgentsLoading, useWorkspace} from "../stores/workspace";
import {useAuth} from "../stores/auth";
import {useChat} from "../stores/chat";
import {BrandMark} from "../desktop/BrandMark";
import {useDesktopUi} from "../desktop/ui";
import {useServerStatus} from "../desktop/useServerStatus";
import {ServerSettingsDialog} from "../features/client/ServerSettingsDialog";
import "./workspace.css";

export function WorkspaceShell({children}:{children:ReactNode}) {
  const {t,hiddenNavItems}=usePreferences();
  const navigate=useNavigate();
  const location=useLocation();
  const screens=Grid.useBreakpoint();
  const compact=screens.lg===false;
  const [drawerOpen,setDrawerOpen]=useState(false);
  const [sidebarCollapsed,setSidebarCollapsed]=useState(false);
  const [agentRailCollapsed,setAgentRailCollapsed]=useState(false);
  const [expandedGroups,setExpandedGroups]=useState<string[]>(["工作区"]);
  const [serverOpen,setServerOpen]=useState(false);
  const [agentName,setAgentName]=useState<string|null>(null);
  const [creatingAgent,setCreatingAgent]=useState(false);
  const openCommand=useDesktopUi((state)=>state.openCommand);
  const server=useServerStatus();

  const agents=useWorkspace((state)=>state.agents);
  const agentsLoading=useAgentsLoading();
  const agentsFailed=useWorkspace((state)=>state.loadFailed);
  const loadAgents=useWorkspace((state)=>state.load);
  const activeAgent=useActiveAgent();
  const setActive=useWorkspace((state)=>state.setActive);
  const me=useAuth((state)=>state.me);
  const signOut=useAuth((state)=>state.signOut);
  const createConversation=useChat((state)=>state.create);

  const view=location.pathname.split("/")[1]||"chat";
  const title=view==="chat" ? activeAgent?.name ?? titleFor(location.pathname) : titleFor(location.pathname);
  const currentGroup=navigation.find((group)=>group.items.some((item)=>item.id===view))?.label;

  // 切到新分组时自动展开一次；用户手动收起后不再强行弹开。
  useEffect(()=>{
    if(!currentGroup) return;
    setExpandedGroups((groups)=>groups.includes(currentGroup)?groups:[...groups,currentGroup]);
  },[currentGroup]);
  const hiddenNavItemSet=new Set(hiddenNavItems);
  const menuItems:MenuItem[]=navigation.map((group)=>({
    key:group.label,
    label:t(group.label),
    children:group.items.filter((item)=>!hiddenNavItemSet.has(item.id))
      .map((item)=>({key:item.id,icon:item.icon,label:t(item.label)})),
  })).filter((group)=>group.children.length>0);

  const closeMobile=()=>setDrawerOpen(false);
  const closeAgentDialog=()=>{
    if(!creatingAgent) setAgentName(null);
  };
  const createAgent=async()=>{
    const name=agentName?.trim();
    if(!name||creatingAgent) return;
    setCreatingAgent(true);
    try {
      if(await useWorkspace.getState().create(name)) setAgentName(null);
    } finally {
      setCreatingAgent(false);
    }
  };

  const agentList=<section className="agent-list" aria-label="Agent">
      <div className="label"><span>Agent</span><span className="rail-actions">
        {!compact&&<Button size="small" type="text" icon={<ChevronLeft size={17}/>} aria-label={t("收起 Agent 列表")}
          title={t("收起 Agent 列表")} onClick={()=>setAgentRailCollapsed(true)}/>} 
        <Button size="small" type="text" icon={<Plus size={18} strokeWidth={1.75}/>}
          aria-label={t("新建 Agent")}
          onClick={()=>{
            closeMobile();
            setAgentName("");
          }}/>
      </span></div>
      {agentsLoading&&<div className="ui-card-loading"><Spin/></div>}
      {agentsFailed&&<Button size="small" onClick={()=>void loadAgents()}>{t("重试")}</Button>}
      {agents.map((agent)=><button type="button" key={agent.id}
        className={`agent ${activeAgent?.id===agent.id?"active":""}`}
        aria-pressed={activeAgent?.id===agent.id}
        onClick={()=>{
          setActive(agent.id);
          closeMobile();
        }}>
        <AgentAvatar agent={agent} size={29} shape="square"/>
        <span><strong>{agent.name}</strong><small>{agent.model}</small></span>
      </button>)}
    </section>;

  const sidebar=<>
    <div className="sidebar-head">
      <BrandMark size={34}/>
      <div className="sidebar-brand-copy">
        <strong>Agent Platform</strong>
        <small>{t("桌面工作区")}</small>
      </div>
      {!compact&&<Button type="text" className="sidebar-collapse-button" icon={<ChevronLeft size={17}/>} 
        aria-label={t("收起主导航")} title={t("收起主导航")} onClick={()=>setSidebarCollapsed(true)}/>} 
    </div>
    <button type="button" className="sidebar-command" onClick={()=>{openCommand();closeMobile();}}>
      <Search size={16} aria-hidden="true"/>
      <span>{t("搜索或跳转")}</span>
      <kbd>Ctrl K</kbd>
    </button>
    <div className="sidebar-scroll">
      <nav className="workspace-nav" aria-label={t("工作区导航")}>
        <Menu selectedKeys={[view]} openKeys={expandedGroups}
          onOpenChange={(keys)=>setExpandedGroups(keys)}
          items={menuItems}
          onClick={({key})=>{
            navigate(viewPath(key));
            closeMobile();
          }}/>
      </nav>
      {compact&&view==="chat"&&agentList}
    </div>
    <footer>
      <NavLink className="workspace-settings" to={viewPath(settingsItem.id)} onClick={closeMobile}>
        {settingsItem.icon}{t(settingsItem.label)}
      </NavLink>
      <div className="sidebar-user">
        {/* 用户用名字做 seed：initials 风格直接把名字首字渲染出来，
            和原来的首字母方块语义一致，只是配色更活。 */}
        <DiceAvatar seed={me?.name ?? "user"} kind="user" size={30}/>
        <span className="sidebar-user-copy">
          <strong>{me?.name ?? t("当前用户")}</strong>
          <small>{me?.role ?? ""}</small>
        </span>
        <Dropdown menu={{
          items:[
            {key:"server",label:t("服务器连接")},
            {key:"signout",label:t("退出登录")},
          ],
          onClick:({key})=>{
            if(key==="signout") signOut();
            if(key==="server") setServerOpen(true);
          },
        }}>
          <Button type="text" className="sidebar-user-menu" aria-label={t("账号菜单")}
            icon={<Ellipsis size={18}/>}/>
        </Dropdown>
      </div>
    </footer>
  </>;

  return <div className="shell workspace">
    {!compact&&!sidebarCollapsed&&<aside className="sidebar">{sidebar}</aside>}
    <Drawer placement="left" width={280} open={compact&&drawerOpen} onClose={closeMobile}>
      <div className="drawer-sidebar">{sidebar}</div>
    </Drawer>
    <main className="workspace-main" data-view={view}>
      <header className="workspace-header">
        {!compact&&sidebarCollapsed&&<Button type="text" className="panel-expand-button"
          icon={<ChevronRight size={18}/>} aria-label={t("展开主导航")} title={t("展开主导航")}
          onClick={()=>setSidebarCollapsed(false)}/>} 
        {compact&&<Button type="text" className="sidebar-toggle" icon={<MenuIcon size={18} strokeWidth={1.75}/>}
          aria-label={t("打开导航")} onClick={()=>setDrawerOpen(true)}/>}
        <div className="workspace-heading">
          <div className="workspace-crumb">
            <span>Agent Platform</span>
            <span aria-hidden="true">/</span>
            <span>{currentGroup ? t(currentGroup) : t("工作区")}</span>
          </div>
          <h1>
            <span className="workspace-title-icon" aria-hidden="true">{navItems.find((item)=>item.id===view)?.icon}</span>
            {view==="chat" ? title : t(title)}
          </h1>
        </div>
        <div className="workspace-actions">
          <button type="button" className="workspace-command" onClick={openCommand}>
            <Search size={15} aria-hidden="true"/>
            <span>{t("搜索")}</span>
            <kbd>Ctrl K</kbd>
          </button>
          {view==="chat"&&activeAgent&&<Button type="primary"
            icon={<Plus size={16}/>}
            onClick={()=>void createConversation()}>{t("新建会话")}</Button>}
        </div>
      </header>
      {view==="chat"?<div className="workspace-chat-body">
        {!compact&&!agentRailCollapsed&&<aside className="workspace-agent-rail">{agentList}</aside>}
        {!compact&&agentRailCollapsed&&<button type="button" className="agent-rail-expand"
          aria-label={t("展开 Agent 列表")} title={t("展开 Agent 列表")}
          onClick={()=>setAgentRailCollapsed(false)}><ChevronRight size={18}/></button>}
        {children}
      </div>:children}
      <footer className="workspace-statusbar">
        <span className={`status-chip is-${server.status}`}>
          <span className="status-dot" aria-hidden="true"/>
          {server.status==="online"?t("服务已连接"):server.status==="checking"?t("正在连接…"):t("服务未连接")}
        </span>
        <span className="status-divider" aria-hidden="true">·</span>
        <button type="button" className="status-server" onClick={()=>setServerOpen(true)}>
          <Server size={12} aria-hidden="true"/>{server.address}
        </button>
        <span className="status-spacer"/>
        <span className="status-meta">v{server.version || "0.1.0"}</span>
        <span className="status-meta status-desktop">Desktop</span>
      </footer>
    </main>
    <ServerSettingsDialog open={serverOpen} onOpenChange={setServerOpen}/>
    <Modal open={agentName!==null} title={t("新建 Agent")} onCancel={closeAgentDialog}
      maskClosable={!creatingAgent} closable={!creatingAgent} width={400}
      footer={<>
        <Button onClick={closeAgentDialog} disabled={creatingAgent}>{t("取消")}</Button>
        <Button type="primary" loading={creatingAgent} disabled={!agentName?.trim()}
          onClick={()=>void createAgent()}>{t("确定")}</Button>
      </>}>
      <form onSubmit={(event)=>{event.preventDefault();void createAgent();}}>
        <label htmlFor="sidebar-agent-name">{t("Agent 名称")}</label>
        <Input id="sidebar-agent-name" value={agentName??""} autoFocus disabled={creatingAgent}
          onChange={(event)=>setAgentName(event.target.value)}/>
      </form>
    </Modal>
  </div>;
}
