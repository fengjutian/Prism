import {useEffect, useRef, useState} from "react";
import {NavLink, useLocation, useNavigate} from "react-router-dom";
import {Tooltip, Button, Drawer, Grid, Input, Menu, Spin, UnstyledButton} from "@prism/ui";
import {AgentAvatar} from "@shared/app/AgentAvatar";
import type {MenuItem} from "@prism/ui";
import {
  Blocks,
  Check,
  ChevronDown,
  Ellipsis,
  FileText,
  Presentation,
  Sheet,
  Network,
  Workflow,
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
import type {Agent, PluginApp} from "../types";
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

/** 顶部 Dock 只显示用户手动添加的 Agent，全部智能体收进右侧抽屉。 */

export function WorkspaceShell({children}: {children: ReactNode}) {
  const {t, hiddenNavItems, language} = usePreferences();
  const navigate = useNavigate();
  const location = useLocation();
  const screens = Grid.useBreakpoint();
  const compact = screens.lg === false;
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [moreAgentsOpen, setMoreAgentsOpen] = useState(false);
  const [agentSearch, setAgentSearch] = useState("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<string[]>(["工作区"]);
  const [serverOpen, setServerOpen] = useState(false);
  const openCommand = useDesktopUi((state) => state.openCommand);
  const server = useServerStatus();
  const me = useAuth((state) => state.me);
  const expire = useAuth((state) => state.expire);
  const [endingImpersonation, setEndingImpersonation] = useState(false);
  const [pluginApps, setPluginApps] = useState<PluginApp[]>([]);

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
  const dockAgentIds = useWorkspace((state) => state.dockAgentIds);
  const agentsLoading = useAgentsLoading();
  const agentsFailed = useWorkspace((state) => state.loadFailed);
  const loadAgents = useWorkspace((state) => state.load);
  const activeAgent = useActiveAgent();
  const setActive = useWorkspace((state) => state.setActive);
  const addToDock = useWorkspace((state) => state.addToDock);
  const removeFromDock = useWorkspace((state) => state.removeFromDock);
  const moveAgent = useWorkspace((state) => state.moveAgent);
  const runningAgentIds = useChat((state) => state.runningAgentIds);

  const view = location.pathname.split("/")[1] || "chat";
  const [officeOpen, setOfficeOpen] = useState(() => {
    try {
      return localStorage.getItem("workspace.officeOpen") === "true";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    if (/^\/office(?:\/|$)/.test(location.pathname)) setOfficeOpen(true);
  }, [location.pathname]);
  const officeApps = [
    {
      key: "office",
      app: "Word",
      label: t("智能文档"),
      icon: <FileText color="#3478d4" />,
      hint: t("撰写和编辑 Word 文档"),
    },
    {
      key: "office/excel",
      app: "Excel",
      label: t("智能表格"),
      icon: <Sheet color="#17945c" />,
      hint: t("整理和分析 Excel 数据"),
    },
    {
      key: "office/ppt",
      app: "PPT",
      label: t("智能演示"),
      icon: <Presentation color="#df632e" />,
      hint: t("制作 PowerPoint 演示文稿"),
    },
    {
      key: "office/visio",
      app: "Visio",
      label: t("智能绘图"),
      icon: <Workflow color="#8561ca" />,
      hint: t("绘制 Visio 流程图"),
    },
    {
      key: "office/mindmap",
      app: "MindMap",
      label: t("智能导图"),
      icon: <Network color="#0d9488" />,
      hint: t("生成思维导图"),
    },
  ];
  const pathParts = location.pathname.split("/").filter(Boolean);
  const currentPluginApp =
    view === "plugin-app"
      ? pluginApps.find((app) => app.plugin === pathParts[1] && app.id === pathParts[2])
      : undefined;
  const pluginAppLabel = (app: PluginApp) => app.labels[language] ?? app.labels.en ?? app.name;
  const agentStripRef = useRef<HTMLElement>(null);
  const pendingPin = useRef<string | null>(null);
  useEffect(() => {
    if (compact || view !== "chat" || agentsLoading) return;
    const strip = agentStripRef.current;
    const target = pendingPin.current ?? activeAgent?.id;
    pendingPin.current = null;
    if (!strip || !target || !dockAgentIds.includes(target)) return;
    const item = Array.from(strip.querySelectorAll<HTMLElement>("[data-agent-id]")).find(
      (node) => node.dataset.agentId === target,
    );
    item?.scrollIntoView?.({block: "nearest", inline: "nearest"});
  }, [compact, view, activeAgent?.id, dockAgentIds, agentsLoading]);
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
  useEffect(() => {
    if (!me || view !== "plugin-app") return;
    let alive = true;
    void api
      .pluginApps()
      .then((apps) => {
        if (alive) setPluginApps(apps);
      })
      .catch(() => {
        if (alive) setPluginApps([]);
      });
    return () => {
      alive = false;
    };
  }, [me, view]);

  const title =
    view === "chat"
      ? (activeAgent?.name ?? titleFor(location.pathname))
      : view === "plugin-app"
        ? currentPluginApp
          ? pluginAppLabel(currentPluginApp)
          : t("插件应用")
        : titleFor(location.pathname);
  // 个人资料不在侧边导航里（入口在账号菜单），但它确实属于「账号」这一类。
  const currentGroup =
    view === "plugin-app"
      ? "工作区"
      : (navigation.find((group) => group.items.some((item) => item.id === view))?.label ??
        (view === "profile" ? "账号" : undefined));

  // 切到新分组时自动展开一次；用户手动收起后不再强行弹开。
  useEffect(() => {
    if (!currentGroup) return;
    setExpandedGroups((groups) => (groups.includes(currentGroup) ? groups : [...groups, currentGroup]));
  }, [currentGroup]);
  const hiddenNavItemSet = new Set(hiddenNavItems);
  const menuItems: MenuItem[] = [
    ...navigation
      .map((group) => ({
        key: group.label,
        label: t(group.label),
        children: group.items
          .filter(
            (item) =>
              !hiddenNavItemSet.has(item.id) &&
              (!item.permission || me?.permissions.includes(item.permission)),
          )
          .flatMap((item): MenuItem[] =>
            item.id === "office"
              ? [
                  {
                    key: "office-toggle",
                    icon: item.icon,
                    label: (
                      <span className="office-nav-label">
                        {t("智能办公")}
                        <ChevronDown aria-hidden="true" size={15} data-open={officeOpen} />
                      </span>
                    ),
                  },
                  ...(officeOpen
                    ? officeApps.map(({key, app, icon, label, hint}) => ({
                        key,
                        icon,
                        label: (
                          <span className="office-app-label" title={hint}>
                            {label}
                            <small>{app}</small>
                          </span>
                        ),
                      }))
                    : []),
                ]
              : [{key: item.id, icon: item.icon, label: t(item.label)}],
          ),
      }))
      .filter((group) => group.children.length > 0),
  ];
  const selectedKeys = [
    view === "office" && ["ppt", "visio", "excel", "mindmap"].includes(pathParts[1])
      ? `office/${pathParts[1]}`
      : view === "plugin-app"
        ? "plugins"
        : view,
  ];

  const closeMobile = () => setDrawerOpen(false);
  // 评测 Agent 不再单独折叠，和普通 Agent 一起出现在右侧「所有智能体」抽屉里。
  const allAgents = [...agents, ...evalAgents];
  // 顶部 Dock 只展示用户手动添加过的 Agent，顺序就是用户拖出来的 Dock 顺序。
  const dockAgents = dockAgentIds
    .map((id) => allAgents.find((agent) => agent.id === id))
    .filter((agent): agent is Agent => agent !== undefined);
  // 窄屏没有顶部 Dock，侧栏仍列出全部 Agent，便于直接切换。
  const visibleStripAgents = compact ? allAgents : dockAgents;
  const allAgentsTitle = t("所有智能体 ({0})", allAgents.length);
  const query = agentSearch.trim().toLowerCase();
  const drawerAgents = query
    ? allAgents.filter((agent) => `${agent.name} ${agent.model ?? ""}`.toLowerCase().includes(query))
    : allAgents;

  /** 根据指针位置算出要插到哪个 Agent 的前面/后面；横向标签条用 X，侧栏用 Y。 */
  function agentDropAtPoint(x: number, y: number): {id: string; side: "before" | "after"} | null {
    const element = document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-agent-id]");
    const targetId = element?.dataset.agentId;
    const draggedId = pointerDragRef.current?.id;
    if (!element || !targetId || !draggedId) return null;
    const dragged = allAgents.find((item) => item.id === draggedId);
    // Dock 里跨真实 Agent / 评测 Agent 排序是有意义的；窄屏侧栏仍按两组限制。
    const horizontal = Boolean(element.closest(".workspace-agent-strip"));
    const target = allAgents.find((item) => item.id === targetId);
    if (!dragged || !target) return null;
    if (!horizontal && Boolean(dragged.is_eval) !== Boolean(target.is_eval)) return null;
    const rect = element.getBoundingClientRect();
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

  function renderAgentButton(agent: Agent) {
    const selected = activeAgent?.id === agent.id;
    return (
      <Button
        type="button"
        key={agent.id}
        data-agent-id={agent.id}
        draggable={false}
        title={t("拖拽排序")}
        className={`agent ${agent.is_eval ? "is-eval" : ""} ${selected ? "active" : ""} ${draggingAgentId === agent.id ? "is-dragging" : ""} ${dropTarget?.id === agent.id ? `is-drop-${dropTarget.side}` : ""}`}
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
          closeMobile();
        }}
      >
        <AgentAvatar agent={agent} size={compact ? 29 : 22} shape="square" />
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

  /** 右侧「所有智能体」抽屉里的条目：点卡片切换 Agent，右侧按钮决定是否固定在 Dock。 */
  function renderDrawerAgent(agent: Agent) {
    const selected = activeAgent?.id === agent.id;
    const docked = dockAgentIds.includes(agent.id);
    const dockLabel = docked ? t("从 Dock 移除 {0}", agent.name) : t("添加 {0} 到 Dock", agent.name);
    return (
      <div
        key={agent.id}
        className={`agent-more-card ${agent.is_eval ? "is-eval" : ""} ${selected ? "active" : ""}`}
      >
        <UnstyledButton
          type="button"
          className="agent-more-item"
          aria-pressed={selected}
          aria-label={runningAgentIds.includes(agent.id) ? `${agent.name} · ${t("正在运行")}` : undefined}
          onClick={() => {
            setActive(agent.id);
            setMoreAgentsOpen(false);
            closeMobile();
          }}
        >
          <AgentAvatar agent={agent} size={30} shape="square" />
          <span>
            <strong>{agent.name}</strong>
            <small>{agent.model}</small>
          </span>
          {runningAgentIds.includes(agent.id) && (
            <Tooltip title={t("正在运行")}>
              <span className="agent-running-dot" aria-hidden="true" />
            </Tooltip>
          )}
        </UnstyledButton>
        <Button
          type="text"
          size="small"
          className={`agent-dock-toggle ${docked ? "is-docked" : ""}`}
          icon={docked ? <Check size={15} aria-hidden="true" /> : <Plus size={15} aria-hidden="true" />}
          aria-pressed={docked}
          aria-label={dockLabel}
          title={dockLabel}
          onClick={() => {
            if (docked) removeFromDock(agent.id);
            else {
              pendingPin.current = agent.id;
              addToDock(agent.id);
            }
          }}
        />
      </div>
    );
  }

  const agentList = (
    <>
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
        {!compact && dockAgents.length === 0 && allAgents.length > 0 && !agentsLoading && !agentsFailed && (
          <span className="agent-dock-empty">{t("从「所有智能体」添加要固定到 Dock 的智能体")}</span>
        )}
        {visibleStripAgents.map((agent) => renderAgentButton(agent))}
      </section>
      {!compact && (
        <Button
          type="button"
          className={`agent agent-more ${moreAgentsOpen ? "active" : ""}`}
          aria-haspopup="dialog"
          aria-expanded={moreAgentsOpen}
          title={t("显示所有智能体")}
          onClick={() => {
            setAgentSearch("");
            setMoreAgentsOpen(true);
          }}
        >
          <Ellipsis size={22} aria-hidden="true" />
          <span>
            <strong>{allAgentsTitle}</strong>
          </span>
        </Button>
      )}
    </>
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
            selectedKeys={selectedKeys}
            openKeys={expandedGroups}
            onOpenChange={(keys) => setExpandedGroups(keys)}
            items={menuItems}
            onClick={({key}) => {
              if (key === "office-toggle") {
                setOfficeOpen(!officeOpen);
                try {
                  localStorage.setItem("workspace.officeOpen", String(!officeOpen));
                } catch {
                  // Storage may be disabled in embedded browsers.
                }
                return;
              }
              navigate(viewPath(String(key)));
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
      <main className="workspace-main" data-view={view} aria-label={view === "chat" ? title : undefined}>
        <header className={view === "chat" ? "workspace-agent-strip" : "workspace-header"}>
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
          {!compact && sidebarCollapsed && view === "office" && !hiddenNavItemSet.has("office") && (
            <nav className="office-shortcuts" aria-label={t("智能办公")}>
              {officeApps.map(({key, app, icon, label}) => (
                <Tooltip key={key} title={label}>
                  <Button
                    type="text"
                    aria-label={app}
                    aria-current={selectedKeys.includes(key) ? "page" : undefined}
                    className="office-shortcut"
                    icon={icon}
                    onClick={() => navigate(viewPath(key))}
                  />
                </Tooltip>
              ))}
            </nav>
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
          {view === "chat" ? (
            !compact && agentList
          ) : (
            <div className="workspace-heading">
              <div className="workspace-crumb">
                <span>Prism</span>
                <span aria-hidden="true">/</span>
                <span>{currentGroup ? t(currentGroup) : t("工作区")}</span>
              </div>
              <h1>
                <span className="workspace-title-icon" aria-hidden="true">
                  {view === "plugin-app" ? (
                    <Blocks size={18} aria-hidden="true" />
                  ) : (
                    navItems.find((item) => item.id === view)?.icon
                  )}
                </span>
                {t(title)}
              </h1>
            </div>
          )}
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
        {view === "chat" ? <div className="workspace-chat-body">{children}</div> : children}
        {view !== "chat" && (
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
            <Button
              type="button"
              className="status-server"
              icon={<Server size={12} aria-hidden="true" />}
              onClick={() => setServerOpen(true)}
            >
              {server.address}
            </Button>
            <span className="status-spacer" />
            <span className="status-meta">{server.version ? `v${server.version}` : ""}</span>
            <span className="status-meta status-desktop">Desktop</span>
          </footer>
        )}
      </main>
      <Drawer
        open={moreAgentsOpen}
        onClose={() => setMoreAgentsOpen(false)}
        width={420}
        className="agent-more-drawer"
        title={allAgentsTitle}
      >
        <div className="agent-more-search">
          <Input
            allowClear
            prefix={<Search size={16} aria-hidden="true" />}
            aria-label={t("搜索智能体")}
            placeholder={t("搜索智能体")}
            value={agentSearch}
            onChange={(event) => setAgentSearch(event.target.value)}
          />
        </div>
        <p className="agent-more-hint">{t("点击添加，将智能体固定到顶部 Dock。")}</p>
        {agentsLoading && (
          <div className="ui-card-loading">
            <Spin />
          </div>
        )}
        {!agentsLoading && query && !drawerAgents.length && (
          <p className="agent-more-hint" role="status">
            {t("没有匹配的结果")}
          </p>
        )}
        <div className="agent-more-list">{drawerAgents.map(renderDrawerAgent)}</div>
      </Drawer>
      <ServerSettingsDialog open={serverOpen} onOpenChange={setServerOpen} />
    </div>
  );
}
