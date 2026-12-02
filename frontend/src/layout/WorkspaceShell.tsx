import {useEffect,useState} from "react";
import {NavLink, useLocation, useNavigate} from "react-router-dom";
import {Avatar, Button, Drawer, Dropdown, Grid, Menu} from "../shared/ui/kit";
import type {MenuItem} from "../shared/ui/kit";
import {Menu as MenuIcon, Plus} from "lucide-react";
import type {ReactNode} from "react";
import {usePreferences} from "../preferences/Preferences";
import {navigation, navItems, settingsItem, titleFor, viewPath} from "../routes/navigation";
import {useActiveAgent, useWorkspace} from "../stores/workspace";
import {useAuth} from "../stores/auth";
import {useChat} from "../stores/chat";
import "./workspace.css";

export function WorkspaceShell({children}:{children:ReactNode}) {
  const {t}=usePreferences();
  const navigate=useNavigate();
  const location=useLocation();
  const screens=Grid.useBreakpoint();
  const compact=screens.lg===false;
  const [drawerOpen,setDrawerOpen]=useState(false);
  const [expandedGroups,setExpandedGroups]=useState<string[]>(["工作区"]);

  const agents=useWorkspace((state)=>state.agents);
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
  const menuItems:MenuItem[]=navigation.map((group)=>({
    key:group.label,
    label:t(group.label),
    children:group.items.map((item)=>({key:item.id,icon:item.icon,label:t(item.label)})),
  }));

  const sidebar=<>
    <div className="brand"><b aria-hidden="true">A</b><strong>Agent Platform</strong></div>
    <div className="sidebar-scroll">
    <nav className="workspace-nav" aria-label={t("工作区导航")}>
      <Menu selectedKeys={[view]} openKeys={expandedGroups}
        onOpenChange={(keys)=>setExpandedGroups(keys)}
        items={menuItems}
        onClick={({key})=>{
          navigate(viewPath(key));
          setDrawerOpen(false);
        }}/>
    </nav>
    {view==="chat"&&agents.length>0&&<section className="agent-list" aria-label="Agent">
      <div className="label">Agent <Button size="small" type="text" icon={<Plus size={18} strokeWidth={1.75}/>}
        aria-label={t("新建 Agent")}
        onClick={()=>{
          const name=window.prompt(t("Agent 名称"));
          if(name?.trim()) void useWorkspace.getState().create(name.trim());
        }}/></div>
      {agents.map((agent)=><button type="button" key={agent.id}
        className={`agent ${activeAgent?.id===agent.id?"active":""}`}
        aria-pressed={activeAgent?.id===agent.id}
        onClick={()=>{
          setActive(agent.id);
          setDrawerOpen(false);
        }}>
        <Avatar size={29} shape="square" style={{background:"var(--accent-soft)",color:"var(--accent)"}}>
          {agent.name[0]?.toUpperCase()}
        </Avatar>
        <span><strong>{agent.name}</strong><small>{agent.model}</small></span>
      </button>)}
    </section>}
    </div>
    <footer>
      <NavLink className="workspace-settings" to={viewPath(settingsItem.id)} onClick={()=>setDrawerOpen(false)}>
        {settingsItem.icon}{t(settingsItem.label)}
      </NavLink>
      <Dropdown menu={{
        items:[{key:"signout",label:t("退出登录")}],
        onClick:({key})=>{ if(key==="signout") signOut(); },
      }}>
        <Button type="text" className="role-badge" aria-label={t("账号菜单")}>
          {me ? `${me.role} · ${me.name}` : "—"}
        </Button>
      </Dropdown>
    </footer>
  </>;

  return <div className="shell workspace">
    {!compact&&<aside className="sidebar">{sidebar}</aside>}
    <Drawer placement="left" width={280} open={compact&&drawerOpen} onClose={()=>setDrawerOpen(false)}>
      <div className="drawer-sidebar">{sidebar}</div>
    </Drawer>
    <main className="workspace-main" data-view={view}>
      <header className="workspace-header">
        {compact&&<Button type="text" icon={<MenuIcon size={18} strokeWidth={1.75}/>} aria-label={t("打开导航")}
          onClick={()=>setDrawerOpen(true)}/>}
        <h1>
          <span className="workspace-title-icon" aria-hidden="true">{navItems.find((item)=>item.id===view)?.icon}</span>
          {view==="chat" ? title : t(title)}
        </h1>
        {view==="chat"&&activeAgent&&<Button type="primary"
          onClick={()=>void createConversation()}>{t("新建会话")}</Button>}
      </header>
      {children}
    </main>
  </div>;
}
