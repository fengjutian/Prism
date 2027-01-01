import {Button} from "@prism/ui";
import {lazy, Suspense, useEffect, useRef} from "react";
import {BrowserRouter, Navigate, Outlet, Route, Routes, useNavigate} from "react-router-dom";
import {enUS, Spin, UiLocaleProvider, zhCN} from "@prism/ui";
import {usePreferences} from "./preferences/Preferences";
import {useAuth} from "./stores/auth";
import {useUi} from "./stores/ui";
import {useWorkspace} from "./stores/workspace";
import {useChat} from "./stores/chat";
import {useProfile} from "./stores/profile";
import {WorkspaceShell} from "./layout/WorkspaceShell";
import {ErrorBoundary} from "@shared/errors/ErrorBoundary";
import {ErrorFallback} from "@shared/errors/ErrorFallback";
import {TitleBar} from "./desktop/TitleBar";
import {CommandPalette} from "./desktop/CommandPalette";
import {RunLogsDrawer} from "./features/runs/RunLogsDrawer";
import {useServerStatus} from "./desktop/useServerStatus";

const LoginPage = lazy(() =>
  import("./pages/auth/DesktopLoginPage").then((module) => ({default: module.DesktopLoginPage})),
);
const ChatPage = lazy(() =>
  import("./pages/workspace/ChatPage").then((module) => ({default: module.ChatPage})),
);
const TasksPage = lazy(() =>
  import("./pages/workspace/tasks/TasksPage").then((module) => ({default: module.TasksPage})),
);
const SearchPage = lazy(() =>
  import("./pages/workspace/SearchPage").then((module) => ({default: module.SearchPage})),
);
const SkillsPage = lazy(() =>
  import("./pages/agents/SkillsPage").then((module) => ({default: module.SkillsPage})),
);
const ToolsPage = lazy(() =>
  import("./pages/agents/ToolsPage").then((module) => ({default: module.ToolsPage})),
);
const RunsPage = lazy(() =>
  import("./pages/operations/runs/RunsPage").then((module) => ({default: module.RunsPage})),
);
const RunLogsPage = lazy(() => import("./pages/operations/runs/RunLogsPage"));
const ObservabilityPage = lazy(() => import("./pages/operations/observability/ObservabilityPage"));
const EvaluationsPage = lazy(() => import("./pages/operations/evaluations/EvaluationsPage"));
const CronPage = lazy(() =>
  import("./pages/operations/CronPage").then((module) => ({default: module.CronPage})),
);
const WorkflowsPage = lazy(() =>
  import("./pages/agents/WorkflowsPage").then((module) => ({default: module.WorkflowsPage})),
);
const ApprovalsPage = lazy(() =>
  import("./pages/operations/ApprovalsPage").then((module) => ({default: module.ApprovalsPage})),
);
const UsagePage = lazy(() =>
  import("./pages/operations/UsagePage").then((module) => ({default: module.UsagePage})),
);
const BrowserPage = lazy(() =>
  import("./pages/operations/BrowserPage").then((module) => ({default: module.BrowserPage})),
);
const OrgPage = lazy(() =>
  import("./pages/administration/OrgPage").then((module) => ({default: module.OrgPage})),
);
const SecretsPage = lazy(() =>
  import("./pages/administration/SecretsPage").then((module) => ({default: module.SecretsPage})),
);
const MemoryPage = lazy(() =>
  import("./pages/workspace/MemoryPage").then((module) => ({default: module.MemoryPage})),
);
const KnowledgePage = lazy(() =>
  import("./pages/workspace/KnowledgePage").then((module) => ({default: module.KnowledgePage})),
);
const CrawlerPage = lazy(() =>
  import("./pages/workspace/CrawlerPage").then((module) => ({default: module.CrawlerPage})),
);
const BridgePage = lazy(() =>
  import("./pages/administration/BridgePage").then((module) => ({default: module.BridgePage})),
);
const PPTStudio = lazy(() => import("./pages/workspace/ppt/PPTStudio"));
const MindMapStudio = lazy(() => import("./pages/workspace/mindmap/MindMapStudio"));
const VisioStudio = lazy(() => import("./pages/workspace/visio/VisioStudio"));
const ExcelStudio = lazy(() => import("./pages/workspace/excel/ExcelStudio"));
const WordStudio = lazy(() =>
  import("./pages/workspace/word/WordStudio").then((module) => ({default: module.WordStudio})),
);
const ArtifactsPage = lazy(() =>
  import("./pages/workspace/ArtifactsPage").then((module) => ({default: module.ArtifactsPage})),
);
const GitPage = lazy(() => import("./pages/workspace/GitPage").then((module) => ({default: module.GitPage})));
const GitRootsPage = lazy(() =>
  import("./pages/administration/GitRootsPage").then((module) => ({default: module.GitRootsPage})),
);
const TerminalPage = lazy(() =>
  import("./pages/workspace/terminal/TerminalPage").then((module) => ({default: module.TerminalPage})),
);
const StudioPage = lazy(() =>
  import("./pages/agents/StudioPage").then((module) => ({default: module.StudioPage})),
);
const ModelCatalogPage = lazy(() =>
  import("./pages/agents/ModelCatalogPage").then((module) => ({default: module.ModelCatalogPage})),
);
const AgentsPage = lazy(() =>
  import("./pages/agents/AgentsPage").then((module) => ({default: module.AgentsPage})),
);
const ChannelsPage = lazy(() =>
  import("./pages/administration/ChannelsPage").then((module) => ({default: module.ChannelsPage})),
);
const GuardrailsPage = lazy(() =>
  import("./pages/administration/GuardrailsPage").then((module) => ({default: module.GuardrailsPage})),
);
const ConfidentialityPage = lazy(() =>
  import("./pages/administration/ConfidentialityPage").then((module) => ({
    default: module.ConfidentialityPage,
  })),
);
const ApiKeysPage = lazy(() =>
  import("./pages/account/ApiKeysPage").then((module) => ({default: module.ApiKeysPage})),
);
const AdminPage = lazy(() =>
  import("./pages/administration/AdminPage").then((module) => ({default: module.AdminPage})),
);
const SettingsPage = lazy(() =>
  import("./pages/account/SettingsPage").then((module) => ({default: module.SettingsPage})),
);
const ProfilePage = lazy(() =>
  import("./pages/account/ProfilePage").then((module) => ({default: module.ProfilePage})),
);
const OidcCallbackPage = lazy(() =>
  import("./pages/auth/OidcCallbackPage").then((module) => ({default: module.OidcCallbackPage})),
);
const InvitePage = lazy(() =>
  import("./pages/auth/InvitePage").then((module) => ({default: module.InvitePage})),
);
const OAuthCallbackPage = lazy(() =>
  import("./pages/auth/OAuthCallbackPage").then((module) => ({default: module.OAuthCallbackPage})),
);
const PluginAppPage = lazy(() =>
  import("./pages/workspace/plugin-app/PluginAppPage").then((module) => ({default: module.PluginAppPage})),
);

/** 需要登录的壳：先取身份，再取 Agent 列表，失败按 401 送回登录页。 */
function ProtectedLayout() {
  const token = useAuth((state) => state.token);
  const me = useAuth((state) => state.me);
  const loadMe = useAuth((state) => state.loadMe);
  const loaded = useWorkspace((state) => state.loaded);
  const load = useWorkspace((state) => state.load);
  const handleError = useUi((state) => state.handle);
  // 服务端从离线恢复到在线时重试取身份。
  // 否则一次「后端还没起来」就会让壳永远停在转圈上，用户只能刷新窗口。
  const serverStatus = useServerStatus().status;
  // 同一次失败不能因为 loadingMe 的翻转反复重发请求：只允许一个在途的 /me。
  const meInFlight = useRef(false);

  useEffect(() => {
    if (!token || me) return;
    // 已知离线时先不打：等 health 探测回来再重试，避免在登录壳里来回弹同一条报错。
    if (serverStatus === "offline") return;
    if (meInFlight.current) return;
    meInFlight.current = true;
    loadMe()
      .catch(handleError)
      .finally(() => {
        meInFlight.current = false;
      });
  }, [serverStatus, token, me, loadMe, handleError]);

  useEffect(() => {
    if (!token || !me || loaded) return;
    void load();
  }, [token, me, loaded, load]);

  // 服务端从离线恢复到在线时重试加载 Agent 列表。
  // 否则一次「后端还没起来」就会把工作区永久停在空列表上，
  // 用户只能刷新窗口——这正是当初那条「无法连接服务端」最难受的地方。
  useEffect(() => {
    if (serverStatus !== "online" || !token || !me || loaded) return;
    void load();
  }, [serverStatus, token, me, loaded, load]);

  if (!token) return <Navigate to="/login" replace />;
  if (!me)
    return (
      <div className="boot">
        <Spin size="large" />
      </div>
    );
  return (
    <WorkspaceShell>
      <ErrorBoundary fallback={(reset) => <ErrorFallback compact onReset={reset} />}>
        <Suspense
          fallback={
            <div className="workspace-route-loading">
              <Spin />
            </div>
          }
        >
          <Outlet />
        </Suspense>
      </ErrorBoundary>
    </WorkspaceShell>
  );
}

function AppRoutes() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const token = useAuth((state) => state.token);
  const error = useUi((state) => state.error);
  const errorKind = useUi((state) => state.errorKind);
  const notice = useUi((state) => state.notice);
  const clearError = useUi((state) => state.clearError);
  const clearNotice = useUi((state) => state.clearNotice);
  const serverStatus = useServerStatus().status;

  // 服务端已经恢复却还挂着「无法连接服务端」最误导人：状态条说已连接、提示条说连不上。
  // 只清传输层失败（network），接口返回的业务错误留给用户自己关。
  useEffect(() => {
    if (serverStatus !== "online") return;
    const ui = useUi.getState();
    if (ui.errorKind === "network") ui.clearError();
  }, [serverStatus]);

  useEffect(() => {
    useUi.getState().setUnauthorizedHandler(() => useAuth.getState().expire());
    return () => useUi.getState().setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    if (token) return;
    useChat.getState().reset();
    useWorkspace.getState().reset();
    useProfile.getState().reset();
  }, [token]);

  return (
    <>
      <Suspense
        fallback={
          <div className="boot">
            <Spin size="large" />
          </div>
        }
      >
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/auth/callback" element={<OidcCallbackPage />} />
          <Route path="/invite" element={<InvitePage />} />
          <Route path="/auth/oauth/callback" element={<OAuthCallbackPage />} />
          <Route element={<ProtectedLayout />}>
            <Route index element={<Navigate to="/chat" replace />} />
            <Route path="chat" element={<ChatPage />} />
            <Route path="tasks" element={<TasksPage />} />
            <Route path="search" element={<SearchPage />} />
            <Route path="knowledge" element={<KnowledgePage />} />
            <Route path="crawler" element={<CrawlerPage />} />
            <Route path="skills" element={<SkillsPage />} />
            <Route path="memory" element={<MemoryPage />} />
            <Route path="artifacts" element={<ArtifactsPage />} />
            <Route path="plugins" element={<ToolsPage pluginsOnly />} />
            <Route path="office" element={<Navigate to="/office/word" replace />} />
            <Route path="office/mindmap/:artifactId?" element={<MindMapStudio />} />
            <Route path="office/visio" element={<VisioStudio />} />
            <Route path="office/ppt" element={<PPTStudio />} />
            <Route path="office/excel/:workbookId?" element={<ExcelStudio />} />
            <Route path="office/word/:documentId?" element={<WordStudio />} />
            <Route path="git" element={<GitPage />} />
            <Route path="repodirs" element={<GitRootsPage />} />
            <Route path="terminal" element={<TerminalPage />} />
            <Route path="agents" element={<AgentsPage />} />
            <Route path="models" element={<ModelCatalogPage />} />
            <Route path="studio" element={<StudioPage />} />
            <Route path="channels" element={<ChannelsPage />} />
            <Route path="bridge" element={<BridgePage />} />
            <Route path="guardrails" element={<GuardrailsPage />} />
            <Route path="confidentiality" element={<ConfidentialityPage />} />
            <Route path="keys" element={<ApiKeysPage />} />
            <Route path="admin" element={<AdminPage />} />
            <Route path="settings" element={<SettingsPage />} />
            <Route path="profile" element={<ProfilePage />} />
            <Route path="tools" element={<ToolsPage />} />
            <Route path="runs" element={<RunsPage />} />
            <Route path="observability" element={<ObservabilityPage />} />
            <Route path="evaluations" element={<EvaluationsPage />} />
            <Route path="run-logs" element={<RunLogsPage />} />
            <Route path="cron" element={<CronPage />} />
            <Route path="workflows" element={<WorkflowsPage />} />
            <Route path="approvals" element={<ApprovalsPage />} />
            <Route path="usage" element={<UsagePage />} />
            <Route path="browser" element={<BrowserPage />} />
            <Route path="org" element={<OrgPage />} />
            <Route path="secrets" element={<SecretsPage />} />
            <Route path="teams" element={<Navigate to="/agents?tab=teams" replace />} />
            <Route path="plugin-app/:plugin/:app" element={<PluginAppPage />} />
            <Route path="*" element={<Navigate to="/chat" replace />} />
          </Route>
        </Routes>
      </Suspense>
      {notice && (
        <div className="notice" role="status">
          <b>{t("提示")}</b>
          <span>{notice}</span>
          <Button className="link" onClick={clearNotice} aria-label={t("关闭")}>
            ×
          </Button>
        </div>
      )}
      {error && (
        <div className="error" role="alert">
          <b>{errorKind === "limited" ? t("请求限流") : t("操作失败")}</b>
          <span>{error}</span>
          {/* 连不上服务端时，光报错没有用——给一条能走到「服务器设置」的路。 */}
          {errorKind === "network" && (
            <Button
              type="button"
              className="link error-action"
              onClick={() => {
                clearError();
                navigate("/settings");
              }}
            >
              {t("服务器设置")}
            </Button>
          )}
          <Button type="button" className="link" onClick={clearError} aria-label={t("关闭")}>
            ×
          </Button>
        </div>
      )}
      <RunLogsDrawer />
    </>
  );
}

export default function App() {
  // Router is hoisted: the title bar lives outside .app-content, so the account
  // menu can navigate to /profile instead of doing a full page reload.
  const {language} = usePreferences();
  // 设计系统文案跟随后端语言设置（@prism/ui 不依赖业务 i18n，由这里注入）。
  return (
    <UiLocaleProvider locale={language === "en" ? enUS : zhCN}>
      <BrowserRouter>
        <ErrorBoundary fallback={(reset) => <ErrorFallback onReset={reset} />}>
          <div className="app-frame">
            <TitleBar />
            <div className="app-content">
              <AppRoutes />
              <CommandPalette />
            </div>
          </div>
        </ErrorBoundary>
      </BrowserRouter>
    </UiLocaleProvider>
  );
}
