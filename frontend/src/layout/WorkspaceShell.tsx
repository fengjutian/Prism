import {useEffect, useRef, useState} from "react";
import {NavLink, useLocation, useNavigate} from "react-router-dom";
import {Tooltip, Button, Drawer, Grid, Menu, Spin} from "@prism/ui";
import {AgentAvatar} from "@shared/app/AgentAvatar";
import type {MenuItem} from "@prism/ui";
import {
  Ellipsis,
  FlaskConical,
  Menu as MenuIcon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  Server,
  ShieldAlert,
} from "lucide-react";
import type {PointerEvent, ReactNode} from "react";
import {usePreferences} from "../preferences/Preferences";
import type {Agent} from "../types";
import {navigation, navItems, settingsItem, titleFor, viewPath} from "../routes/navigation";
import {useActiveAgent, useAgentsLoading, useWorkspace} from "../stores/workspace";
import {useChat} from "../stores/chat";
import {useAuth} from "../stores/auth";
import {api} from "../api";
import {BrandMark} from "../desktop/BrandMark";
import {useDesktopUi} from "../desktop/ui";
import {useServerStatus} from "../desktop/useServerStatus";
import {ServerSettingsDialog} from "../features/client/ServerSettingsDialog";
import "./workspace.css";

/** 顶部 Agent 轨道只展示前几个，其余收进右侧「更多」抽屉。 */
const AGENT_STRIP_VISIBLE_LIMIT = 7;

export function WorkspaceShell({children}: {children: ReactNode}) {
  const {t, hiddenNavItems} = usePreferences();
  const navigate = useNavigate();
  const location = useLocation();
  const screens = Grid.useBreakpoint();
  const compact = screens.lg === false;
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [moreAgentsOpen, setMoreAgentsOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<string[]>(["工作区"]);
  const [serverOpen, setServerOpen] = useState(false);
  const openCommand = useDesktopUi((state) => state.openCommand);
  const server = useServerStatus();
  const me = useAuth((state) => state.me);
  const expire = useAuth((state) => state.expire);
  const [endingImpersonation, setEndingImpersonation] = useState(false);

  async function endImpersonation() {
    setEndingImpersonation(true);
    try {
      await api.endImpersonation();
    } catch {
      /* 令牌可能已失效：照样退出 */
    } finally {
      setEndingImpersonation(false);
      expire();
    }
  }

  const agents = useWorkspace((state) => state.agents);
  const evalAgents = useWorkspace((state) => state.evalAgents);
  const showEvalAgents = useWorkspace((state) => state.showEvalAgents);
  const toggleEvalAgents = useWorkspace((state) => state.toggleEvalAgents);
  const agentsLoading = useAgentsLoading();
  const agentsFailed = useWorkspace((state) => state.loadFailed);
  const loadAgents = useWorkspace((state) => state.load);
  const activeAgent = useActiveAgent();
  const setActive = useWorkspace((state) => state.setActive);
  const moveAgent = useWorkspace((state) => state.moveAgent);
  const createConversation = useChat((state) => state.create);
  const runningAgentIds = useChat((state) => state.runningAgentIds);

  const view = location.pathname.split("/")[1] || "chat";
  const agentStripRef = useRef<HTMLElement>(null);
  // 用指针事件自己实现排序：HTML5 拖放在 WebView 里拖 button 不稳定，
  // 而且指针事件同时能覆盖顶部横向标签和窄屏侧栏两套布局。
  const pointerDragRef = useRef<{
    id: string;
    startX: number;
    startY: number;
    active: boolean;
  } | null>(null);
  // 拖拽结束后浏览器偶尔还会补一次 click，用它避免误切换当前 Agent。
  const dragEndedAtRef = useRef(0);
  const [draggingAgentId, setDraggingAgentId] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<{id: string; side: "before" | "after"} | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: 布局/视图变化后需重新绑定滚动处理
  useEffect(() => {
    const strip = agentStripRef.current;
    if (!strip) return;

    function scrollWithWheel(event: WheelEvent) {
      if (!strip || event.ctrlKey || event.shiftKey || event.deltaX || !event.deltaY) return;
      const maxScroll = strip.scrollWidth - strip.clientWidth;
      if (maxScroll <= 0 || (event.deltaY < 0 ? strip.scrollLeft <= 0 : strip.scrollLeft >= maxScroll))
        return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? strip.clientWidth : 1;
      event.preventDefault();
      strip.scrollLeft += event.deltaY * unit;
    }

    strip.addEventListener("wheel", scrollWithWheel, {passive: false});
    return () => strip.removeEventListener("wheel", scrollWithWheel);
  }, [compact, view]);
  const title =
    view === "chat" ? (activeAgent?.name ?? titleFor(location.pathname)) : titleFor(location.pathname);
  // 个人资料不在侧边导航里（入口在账号菜单），但它确实属于「账号」这一类。
  const currentGroup =
    navigation.find((group) => group.items.some((item) => item.id === view))?.label ??
    (view === "profile" ? "账号" : undefined);

  // 切到新分组时自动展开一次；用户手动收起后不再强行弹开。
  useEffect(() => {
    if (!currentGroup) return;
    setExpandedGroups((groups) => (groups.includes(currentGroup) ? groups : [...groups, currentGroup]));
  }, [currentGroup]);
  const hiddenNavItemSet = new Set(hiddenNavItems);
  const menuItems: MenuItem[] = navigation
    .map((group) => ({
      key: group.label,
      label: t(group.label),
      children: group.items
        .filter(
          (item) =>
            !hiddenNavItemSet.has(item.id) && (!item.permission || me?.permissions.includes(item.permission)),
        )
        .map((item) => ({key: item.id, icon: item.icon, label: t(item.label)})),
    }))
    .filter((group) => group.children.length > 0);

  const closeMobile = () => setDrawerOpen(false);
  // 评测 Agent 默认不出现：每跑一次评测就多出好几条，混在真实 Agent 里
  // 会让工作区看着像被污染了。它们在评测侧仍然可查，这里给一个展开开关。
  const stripAgents = showEvalAgents ? [...agents, ...evalAgents] : agents;
  // 窄屏的 Agent 列表本来就在侧栏抽屉里，可以滚动，不分流。
  const visibleStripAgents = compact ? stripAgents : stripAgents.slice(0, AGENT_STRIP_VISIBLE_LIMIT);
  const overflowStripAgents = compact ? [] : stripAgents.slice(AGENT_STRIP_VISIBLE_LIMIT);

  /** 根据指针位置算出要插到哪个 Agent 的前面/后面；横向标签条用 X，侧栏用 Y。 */
  function agentDropAtPoint(x: number, y: number): {id: string; side: "before" | "after"} | null {
    const element = document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-agent-id]");
    const targetId = element?.dataset.agentId;
    const draggedId = pointerDragRef.current?.id;
    if (!element || !targetId || !draggedId) return null;
    const dragged = stripAgents.find((item) => item.id === draggedId);
    const target = stripAgents.find((item) => item.id === targetId);
    // 真实 Agent 与评测 Agent 分属两组，跨组拖拽没有意义。
    if (!dragged || !target || Boolean(dragged.is_eval) !== Boolean(target.is_eval)) return null;
    const rect = element.getBoundingClientRect();
    const horizontal = Boolean(element.closest(".workspace-agent-strip"));
    const side = horizontal
      ? x < rect.left + rect.width / 2
        ? "before"
        : "after"
      : y < rect.top + rect.height / 2
        ? "before"
        : "after";
    return {id: targetId, side};
  }

  function beginAgentPointerDrag(event: PointerEvent<HTMLButtonElement>, agentId: string) {
    // 触摸留给页面的横向滚动；桌面端鼠标/触控笔走拖拽。
    if (event.button !== 0 || event.pointerType === "touch") return;
    event.currentTarget.setPointerCapture(event.pointerId);
    pointerDragRef.current = {
      id: agentId,
      startX: event.clientX,
      startY: event.clientY,
      active: false,
    };
  }

  function moveAgentPointerDrag(event: PointerEvent<HTMLButtonElement>) {
    const drag = pointerDragRef.current;
    if (!drag) return;
    if (!drag.active) {
      if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 5) return;
      drag.active = true;
      setDraggingAgentId(drag.id);
    }
    event.preventDefault();
    const target = agentDropAtPoint(event.clientX, event.clientY);
    setDropTarget((current) =>
      current && current.id === target?.id && current.side === target?.side ? current : target,
    );
  }

  function endAgentPointerDrag(event: PointerEvent<HTMLButtonElement>) {
    const drag = pointerDragRef.current;
    if (!drag) return;
    if (drag.active) {
      const target = agentDropAtPoint(event.clientX, event.clientY);
      if (target && target.id !== drag.id) moveAgent(drag.id, target.id, target.side);
      dragEndedAtRef.current = Date.now();
    }
    pointerDragRef.current = null;
    setDraggingAgentId(null);
    setDropTarget(null);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  function cancelAgentPointerDrag(event: PointerEvent<HTMLButtonElement>) {
    if (!pointerDragRef.current) return;
    pointerDragRef.current = null;
    setDraggingAgentId(null);
    setDropTarget(null);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  function renderAgentButton(agent: Agent, inDrawer = false) {
    const selected = activeAgent?.id === agent.id;
    return (
      <Button
        type="button"
        key={agent.id}
        data-agent-id={agent.id}
        draggable={false}
        title={t("拖拽排序")}
        className={`agent ${agent.is_eval ? "is-eval" : ""} ${selected ? "active" : ""} ${draggingAgentId === agent.id ? "is-dragging" : ""} ${dropTarget?.id === agent.id ? `is-drop-${dropTarget.side}` : ""} ${inDrawer ? "agent-more-item" : ""}`}
        aria-pressed={selected}
        aria-label={runningAgentIds.includes(agent.id) ? `${agent.name} · ${t("正在运行")}` : undefined}
        onDragStart={(event) => event.preventDefault()}
        onPointerDown={(event) => beginAgentPointerDrag(event, agent.id)}
        onPointerMove={moveAgentPointerDrag}
        onPointerUp={endAgentPointerDrag}
        onPointerCancel={cancelAgentPointerDrag}
        onClick={() => {
          // 拖拽落点由 drop 处理；浏览器若补发 click，不要顺带切换当前 Agent。
          if (Date.now() - dragEndedAtRef.current < 200) return;
          setActive(agent.id);
          setMoreAgentsOpen(false);
          closeMobile();
        }}
      >
        <AgentAvatar agent={agent} size={compact ? 29 : inDrawer ? 28 : 22} shape="square" />
        <span>
          <strong>{agent.name}</strong>
          <small>{agent.model}</small>
        </span>
        {runningAgentIds.includes(agent.id) && (
          <Tooltip title={t("正在运行")}>
            <span className="agent-running-dot" aria-hidden="true" />
          </Tooltip>
        )}
      </Button>
    );
  }

  const agentList = (
    <section className="agent-list" aria-label="Agent" ref={compact ? undefined : agentStripRef}>
      {compact && <div className="label">Agent</div>}
      {agentsLoading && (
        <div className="ui-card-loading">
          <Spin />
        </div>
      )}
      {agentsFailed && (
        <Button size="small" onClick={() => void loadAgents()}>
          {t("重试")}
        </Button>
      )}
      {visibleStripAgents.map((agent) => renderAgentButton(agent))}
      {evalAgents.length > 0 && (
        <Button
          type="button"
          className={`agent agent-eval-toggle ${showEvalAgents ? "active" : ""}`}
          aria-pressed={showEvalAgents}
          title={t("评测脚本自动创建的 Agent，默认不显示")}
          onClick={toggleEvalAgents}
        >
          <FlaskConical size={compact ? 29 : 22} aria-hidden="true" />
          <span>
            <strong>{showEvalAgents ? t("收起评测 Agent") : t("评测 Agent ({0})", evalAgents.length)}</strong>
          </span>
        </Button>
      )}
      {overflowStripAgents.length > 0 && (
        <Button
          type="button"
          className={`agent agent-more ${moreAgentsOpen ? "active" : ""}`}
          aria-haspopup="dialog"
          aria-expanded={moreAgentsOpen}
          title={t("显示其余智能体")}
          onClick={() => setMoreAgentsOpen(true)}
        >
          <Ellipsis size={compact ? 29 : 22} aria-hidden="true" />
          <span>
            <strong>{t("更多 ({0})", overflowStripAgents.length)}</strong>
          </span>
        </Button>
      )}
    </section>
  );

  const sidebar = (
    <>
      <div className="sidebar-head">
        <BrandMark size={34} />
        <div className="sidebar-brand-copy">
          <strong>Prism</strong>
          <small>{t("桌面工作区")}</small>
        </div>
        {!compact && (
          <Button
            type="text"
            className="sidebar-collapse-button"
            icon={<PanelLeftClose size={17} strokeWidth={1.75} />}
            aria-label={t("收起主导航")}
            title={t("收起主导航")}
            onClick={() => setSidebarCollapsed(true)}
          />
        )}
      </div>
      <Button
        type="button"
        className="sidebar-command"
        onClick={() => {
          openCommand();
          closeMobile();
        }}
      >
        <Search size={16} aria-hidden="true" />
        <span>{t("搜索或跳转")}</span>
        <kbd>Ctrl K</kbd>
      </Button>
      <div className="sidebar-scroll">
        <nav className="workspace-nav" aria-label={t("工作区导航")}>
          <Menu
            selectedKeys={[view]}
            openKeys={expandedGroups}
            onOpenChange={(keys) => setExpandedGroups(keys)}
            items={menuItems}
            onClick={({key}) => {
              navigate(viewPath(key));
              closeMobile();
            }}
          />
        </nav>
        {compact && view === "chat" && agentList}
      </div>
      <footer>
        <NavLink className="workspace-settings" to={viewPath(settingsItem.id)} onClick={closeMobile}>
          {settingsItem.icon}
          {t(settingsItem.label)}
        </NavLink>
      </footer>
    </>
  );

  return (
    <div className="shell workspace">
      {!compact && !sidebarCollapsed && <aside className="sidebar">{sidebar}</aside>}
      <Drawer placement="left" width={280} open={compact && drawerOpen} onClose={closeMobile}>
        <div className="drawer-sidebar">{sidebar}</div>
      </Drawer>
      <main className="workspace-main" data-view={view}>
        <header className="workspace-header">
          {!compact && sidebarCollapsed && (
            <Button
              type="text"
              className="panel-expand-button"
              icon={<PanelLeftOpen size={18} strokeWidth={1.75} />}
              aria-label={t("展开主导航")}
              title={t("展开主导航")}
              onClick={() => setSidebarCollapsed(false)}
            />
          )}
          {compact && (
            <Button
              type="text"
              className="sidebar-toggle"
              icon={<MenuIcon size={18} strokeWidth={1.75} />}
              aria-label={t("打开导航")}
              onClick={() => setDrawerOpen(true)}
            />
          )}
          <div className="workspace-heading">
            <div className="workspace-crumb">
              <span>Prism</span>
              <span aria-hidden="true">/</span>
              <span>{currentGroup ? t(currentGroup) : t("工作区")}</span>
            </div>
            <h1>
              <span className="workspace-title-icon" aria-hidden="true">
                {navItems.find((item) => item.id === view)?.icon}
              </span>
              {view === "chat" ? title : t(title)}
            </h1>
          </div>
          <div className="workspace-actions">
            <Button type="button" className="workspace-command" onClick={openCommand}>
              <Search size={15} aria-hidden="true" />
              <span>{t("搜索")}</span>
              <kbd>Ctrl K</kbd>
            </Button>
            {view === "chat" && activeAgent && (
              <Button
                type="primary"
                size="small"
                className="workspace-new-conversation"
                icon={<Plus size={14} aria-hidden="true" />}
                onClick={() => void createConversation()}
              >
                {t("新建会话")}
              </Button>
            )}
          </div>
        </header>
        {me?.impersonator && (
          <div className="impersonation-banner" role="status">
            <ShieldAlert size={15} aria-hidden="true" />
            <span>
              {t(
                "正在以 {0} 的身份操作（{1}）",
                me.impersonator,
                me.impersonation_mode === "read_write" ? t("读写") : t("只读"),
              )}
            </span>
            <Button size="small" danger loading={endingImpersonation} onClick={() => void endImpersonation()}>
              {t("结束代操作")}
            </Button>
          </div>
        )}
        {view === "chat" ? (
          <>
            {!compact && <div className="workspace-agent-strip">{agentList}</div>}
            <div className="workspace-chat-body">{children}</div>
          </>
        ) : (
          children
        )}
        <footer className="workspace-statusbar">
          <span className={`status-chip is-${server.status}`}>
            <span className={`status-dot is-${server.status}`} aria-hidden="true" />
            {server.status === "online"
              ? t("服务已连接")
              : server.status === "checking"
                ? t("正在连接…")
                : t("服务未连接")}
          </span>
          <span className="status-divider" aria-hidden="true">
            ·
          </span>
          <Button type="button" className="status-server" onClick={() => setServerOpen(true)}>
            <Server size={12} aria-hidden="true" />
            {server.address}
          </Button>
          <span className="status-spacer" />
          <span className="status-meta">{server.version ? `v${server.version}` : ""}</span>
          <span className="status-meta status-desktop">Desktop</span>
        </footer>
      </main>
      <Drawer
        open={moreAgentsOpen}
        onClose={() => setMoreAgentsOpen(false)}
        width={340}
        title={t("更多智能体 ({0})", overflowStripAgents.length)}
      >
        <div className="agent-more-list">
          {overflowStripAgents.map((agent) => renderAgentButton(agent, true))}
        </div>
      </Drawer>
      <ServerSettingsDialog open={serverOpen} onOpenChange={setServerOpen} />
    </div>
  );
}
