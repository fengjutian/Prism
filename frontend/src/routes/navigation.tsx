import {
  Activity,
  BriefcaseBusiness,
  Puzzle,
  ClipboardList,
  ClipboardCheck as AuditOutlined,
  ChartNoAxesColumn as BarChartOutlined,
  Bug,
  Boxes,
  Cable as BridgeOutlined,
  GitBranch as BranchesOutlined,
  Lightbulb as BulbOutlined,
  Clock as ClockCircleOutlined,
  Globe as GlobeOutlined,
  MessageCircle as CommentOutlined,
  SlidersHorizontal as ControlOutlined,
  Database as DatabaseOutlined,
  FolderGit2,
  Inbox as InboxOutlined,
  KeyRound as KeyOutlined,
  Layers as LayersOutlined,
  Lock as LockOutlined,
  Workflow as PartitionOutlined,
  CirclePlay as PlayCircleOutlined,
  Bot as RobotOutlined,
  Rocket as RocketOutlined,
  Search as SearchOutlined,
  Settings as SettingOutlined,
  ShieldCheck,
  SquareTerminal,
  UserRound,
  Users as TeamOutlined,
  Zap as ThunderboltOutlined,
  Wrench as ToolOutlined,
} from "lucide-react";
import type {ReactNode} from "react";

export interface NavItem {
  id: string;
  label: string;
  title: string;
  icon: ReactNode;
  permission?: string;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

/** 侧边导航 = 路由表：id 同时是 /<id> 路径。 */
export const navigation: NavGroup[] = [
  {
    label: "工作区",
    items: [
      {id: "chat", label: "对话", title: "对话", icon: <CommentOutlined />},
      {id: "tasks", label: "任务", title: "任务", icon: <RocketOutlined />},
      {id: "search", label: "搜索", title: "工作区搜索", icon: <SearchOutlined />},
      {id: "knowledge", label: "知识库", title: "知识库", icon: <DatabaseOutlined />},
      {id: "crawler", label: "爬虫", title: "网页爬虫", icon: <Bug />},
      {id: "memory", label: "记忆", title: "长期记忆", icon: <BulbOutlined />},
      {id: "artifacts", label: "产物", title: "产物", icon: <InboxOutlined />},
      {id: "plugins", label: "插件", title: "插件", icon: <Puzzle />, permission: "read"},
      {id: "office", label: "智能办公", title: "Word 工作台", icon: <BriefcaseBusiness />},
      {id: "git", label: "仓库", title: "代码仓库", icon: <BranchesOutlined />},
      {id: "terminal", label: "终端", title: "命令终端", icon: <SquareTerminal />},
    ],
  },
  {
    label: "Agent 配置",
    items: [
      {id: "studio", label: "Agent Studio", title: "Agent Studio", icon: <RocketOutlined />},
      {id: "agents", label: "Agent 管理", title: "Agent 管理", icon: <RobotOutlined />},
      {id: "models", label: "模型配置", title: "模型配置", icon: <Boxes />, permission: "write:keys"},
      {id: "channels", label: "渠道", title: "多渠道网关（钉钉 / 微信）", icon: <CommentOutlined />},
      {id: "bridge", label: "互联", title: "实例互联（跨实例 Agent）", icon: <BridgeOutlined />},
      {id: "skills", label: "技能", title: "技能", icon: <ThunderboltOutlined />},
      {id: "tools", label: "工具", title: "工具与策略", icon: <ToolOutlined />},
      {id: "workflows", label: "编排", title: "工作流编排", icon: <PartitionOutlined />},
    ],
  },
  {
    label: "运行监控",
    items: [
      {id: "runs", label: "运行", title: "运行与审计", icon: <PlayCircleOutlined />},
      {id: "observability", label: "可观测中心", title: "可观测中心", icon: <Activity />, permission: "read"},
      {id: "evaluations", label: "评测中心", title: "评测中心", icon: <ClipboardList />, permission: "read"},
      {id: "run-logs", label: "运行日志", title: "运行日志", icon: <SquareTerminal />},
      {id: "cron", label: "定时", title: "定时任务", icon: <ClockCircleOutlined />},
      {id: "approvals", label: "审批", title: "人工审批", icon: <AuditOutlined />},
      {id: "usage", label: "用量", title: "用量", icon: <BarChartOutlined />},
      {id: "browser", label: "浏览器", title: "浏览器会话", icon: <GlobeOutlined />},
    ],
  },
  {
    label: "组织与权限",
    items: [
      {id: "org", label: "组织", title: "组织与成员", icon: <TeamOutlined />},
      {id: "secrets", label: "凭据", title: "凭据（Secret）", icon: <LockOutlined />},
      {id: "guardrails", label: "安全管理", title: "安全管理", icon: <ShieldCheck />},
      {id: "confidentiality", label: "数据分级", title: "数据分级与保密", icon: <LayersOutlined />},
      {id: "repodirs", label: "仓库目录", title: "仓库目录（平台超管）", icon: <FolderGit2 />},
      {id: "keys", label: "API 密钥", title: "API 密钥", icon: <KeyOutlined />},
      {id: "admin", label: "平台管理", title: "平台管理（超管）", icon: <ControlOutlined />},
    ],
  },
];

export const settingsItem: NavItem = {
  id: "settings",
  label: "设置",
  title: "偏好设置",
  icon: <SettingOutlined />,
};
/** 个人资料只从右上角账号菜单进，不占侧边导航，但标题/面包屑要认得出它。 */
export const profileItem: NavItem = {
  id: "profile",
  label: "个人资料",
  title: "个人资料",
  icon: <UserRound />,
};
export const navItems: NavItem[] = [...navigation.flatMap((group) => group.items), settingsItem, profileItem];

export function viewPath(id: string): string {
  return `/${id}`;
}

export function titleFor(pathname: string): string {
  if (/^\/office\/excel(?:\/|$)/.test(pathname)) return "Excel 工作台";
  if (/^\/office\/visio\/?$/.test(pathname)) return "Visio 工作台";
  if (/^\/office\/ppt\/?$/.test(pathname)) return "PPT 工作台";
  const id = pathname.split("/")[1] ?? "chat";
  return navItems.find((item) => item.id === id)?.title ?? "对话";
}
