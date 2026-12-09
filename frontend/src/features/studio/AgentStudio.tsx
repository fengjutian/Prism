import {Input as ShadInput, Button as ShadButton, Textarea as ShadTextarea} from "@ui/shadcn";
import {lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState} from "react";
import {Link, useSearchParams} from "react-router-dom";
import {
  Alert,
  App,
  AutoComplete,
  Button,
  Card,
  Checkbox,
  Empty,
  Field,
  Input,
  Modal,
  Select,
  Slider,
  Space,
  Spin,
  Switch,
  Tag,
  Tooltip,
  Typography,
} from "@ui/kit";
import {AgentAvatar} from "@shared/app/AgentAvatar";
import {
  BUILTIN_AVATAR_CATEGORIES,
  BUILTIN_AVATARS,
  BuiltinAvatar,
  builtinAvatarFile,
} from "@ui/BuiltinAvatar";
import {api, sendMessageStream} from "../../api";
import type {
  Agent,
  AgentRelease,
  AgentTool,
  AgentVersion,
  QuickPrompt,
  Run,
  RunEvent,
  Secret,
  Skill,
} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import {time} from "../../shared/format";
import {DEFAULT_SYSTEM_PROMPT} from "../../shared/defaultPrompt";
// 只取类型：组件本体是懒加载的，类型导入编译后不留痕迹，不影响分包。
import type {CompositionToolsState} from "./AgentCompositionGraph";
import {
  ArrowUp,
  ChevronRight,
  CircleHelp,
  History,
  KeyRound,
  MessageSquareText,
  Network,
  Plus,
  RefreshCw,
  Rocket,
  Save,
  Sparkles,
  Trash2,
  UserRound,
  Workflow,
  Wrench,
} from "lucide-react";
import "./studio.css";

const PromptMarkdownEditor = lazy(() => import("./PromptMarkdownEditor"));

/** Studio 的分区。顺序就是「先定是谁 → 再定怎么想 → 再定能用什么 → 看结构 → 最后发」。 */
const SECTIONS = [
  {key: "identity", label: "身份", icon: UserRound},
  {key: "prompt", label: "模型与提示词", icon: Sparkles},
  {key: "capabilities", label: "技能与凭据", icon: KeyRound},
  {key: "tools", label: "工具与策略", icon: Wrench},
  {key: "graph", label: "组成图", icon: Network},
  {key: "orchestration", label: "编排", icon: Workflow},
  {key: "publish", label: "版本与发布", icon: Rocket},
] as const;
type SectionKey = (typeof SECTIONS)[number]["key"];

const AgentCompositionGraph = lazy(() =>
  import("./AgentCompositionGraph").then((module) => ({default: module.AgentCompositionGraph})),
);

const WorkflowsPanel = lazy(() =>
  import("../workflows/WorkflowsPanel").then((module) => ({default: module.WorkflowsPanel})),
);

const MAX_QUICK_PROMPTS = 12;

/**
 * 一份工具清单，以及**它属于哪个 Agent**。
 *
 * 工具来自异步接口（`GET /agents/{id}/tools`），而 Agent 可以随时切换：
 * 切换后到新数据回来之前，手上那份清单属于**上一个** Agent。带着归属一起存，
 * 渲染时就能判断「这份数据是不是当前 Agent 的」，不会把别人的工具画到当前
 * Agent 的组成图上——那会让看图的人按错误的授权做判断。
 */
export interface ToolsSnapshot {
  /** 这份清单属于哪个 Agent；null = 还没有任何 Agent 的数据。 */
  agentId: string | null;
  items: AgentTool[];
  loading: boolean;
  /** 最近一次加载失败的原因；空串表示没失败过。 */
  error: string;
}

export interface StudioDraft {
  name: string;
  description: string;
  model: string;
  system_prompt: string;
  skill_names: string[];
  secret_names: string[];
  /** 呈现层：聊天空态的欢迎语与快捷提示，不进版本快照。 */
  welcome_message: string;
  quick_prompts: QuickPrompt[];
  /** 语义缓存：按 Agent opt-in，默认关；与版本快照无关。 */
  semantic_cache_enabled: boolean;
  directory_guard_enabled: boolean;
  local_directory_access: NonNullable<Agent["local_directory_access"]>;
}

/** 把 Agent 转成可编辑草稿；新建/切换 Agent 时都从同一处生成，避免两套默认值。 */
export function draftFromAgent(agent: Agent | null): StudioDraft {
  return {
    name: agent?.name ?? "",
    description: agent?.description ?? "",
    model: agent?.model ?? "",
    system_prompt: agent?.system_prompt ?? DEFAULT_SYSTEM_PROMPT,
    skill_names: [...(agent?.skill_names ?? [])],
    secret_names: [...(agent?.secret_names ?? [])],
    welcome_message: agent?.welcome_message ?? "",
    quick_prompts: (agent?.quick_prompts ?? []).map((item) => ({
      title: item.title ?? "",
      prompt: item.prompt ?? "",
      ...(item.icon !== undefined ? {icon: item.icon} : {}),
      ...(item.color !== undefined ? {color: item.color} : {}),
    })),
    semantic_cache_enabled: agent?.semantic_cache_enabled ?? false,
    directory_guard_enabled: agent?.directory_guard_enabled ?? false,
    local_directory_access: agent?.local_directory_access ?? "deny",
  };
}

/** 草稿与已保存配置的差异字段（中文标签），用于「未保存」提示与体积很小的测试。 */
export function draftDiff(draft: StudioDraft, agent: Agent | null): string[] {
  if (!agent) return [];
  const changed: string[] = [];
  if (draft.name.trim() !== agent.name) changed.push("名称");
  if (draft.description.trim() !== (agent.description ?? "")) changed.push("描述");
  if (draft.model.trim() !== agent.model) changed.push("模型");
  if (draft.system_prompt !== agent.system_prompt) changed.push("系统提示词");
  if (draft.directory_guard_enabled !== (agent.directory_guard_enabled ?? false)) changed.push("目录隔离");
  if (draft.local_directory_access !== (agent.local_directory_access ?? "deny")) changed.push("本地目录权限");
  if (!sameSet(draft.skill_names, agent.skill_names)) changed.push("技能");
  if (!sameSet(draft.secret_names, agent.secret_names ?? [])) changed.push("凭据");
  if (draft.welcome_message.trim() !== (agent.welcome_message ?? "")) changed.push("欢迎语");
  if (promptSignature(draft.quick_prompts) !== promptSignature(agent.quick_prompts ?? [])) {
    changed.push("快捷提示");
  }
  if (draft.semantic_cache_enabled !== (agent.semantic_cache_enabled ?? false)) {
    changed.push("语义缓存");
  }
  return changed;
}

/** 只比较会落库的四个字段；缺省 icon/color 与空串等价，改不改样式不算内容变化。 */
function promptSignature(prompts: QuickPrompt[]): string {
  return JSON.stringify(prompts.map((item) => [item.title, item.prompt, item.icon ?? "", item.color ?? ""]));
}

function sameSet(left: string[], right: string[]): boolean {
  if (left.length !== right.length) return false;
  const set = new Set(right);
  return left.every((item) => set.has(item));
}

interface PreviewMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  tools?: string[];
}

const MAX_SKILLS = 20;

function statusTag(status: string) {
  const color =
    status === "succeeded"
      ? "success"
      : status === "failed"
        ? "error"
        : status === "running"
          ? "processing"
          : status === "waiting_approval"
            ? "warning"
            : "default";
  return <Tag color={color}>{status}</Tag>;
}

/**
 * Agent Studio：单个 Agent 的一站式工作台。
 *
 * 与「Agent 管理」列表 + 抽屉编辑的分工：
 * - 列表页负责批量浏览、模板/人设创建与快速编辑；
 * - Studio 负责坐下来把一个 Agent 调好：左侧切 Agent，中间改配置，右侧用**真实运行**
 *   验证，最后在同一页存版本、发布灰度。
 *
 * 预览刻意走已保存配置：请求由后端按 `agents` 当前行（或发布快照）组装，
 * 前端草稿不会凭空进入模型上下文。有未保存改动时明确提示先保存，避免「改了却没生效」
 * 的误判。
 */
export function AgentStudio() {
  const {t, language} = usePreferences();
  const {message} = App.useApp();
  const [params, setParams] = useSearchParams();
  const handleError = useUi((state) => state.handle);
  const me = useAuth((state) => state.me);
  const agents = useWorkspace((state) => state.agents);
  const activeAgentId = useWorkspace((state) => state.activeAgentId);
  const setActive = useWorkspace((state) => state.setActive);
  const upsert = useWorkspace((state) => state.upsert);

  const canWrite = me?.permissions.includes("write:agents") ?? false;
  const requested = params.get("agent");
  const selected =
    agents.find((agent) => agent.id === requested) ??
    agents.find((agent) => agent.id === activeAgentId) ??
    agents[0] ??
    null;

  const [section, setSection] = useState<SectionKey>("identity");
  const agentListRef = useRef<HTMLDivElement | null>(null);
  const [canPageRight, setCanPageRight] = useState(false);
  const [draft, setDraft] = useState<StudioDraft>(() => draftFromAgent(selected));
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [newName, setNewName] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [avatarBusy, setAvatarBusy] = useState(false);
  const [avatarPickerAgentId, setAvatarPickerAgentId] = useState<string | null>(null);
  const [avatarCategory, setAvatarCategory] = useState<(typeof BUILTIN_AVATAR_CATEGORIES)[number]>("机器人");
  const avatarPresets = BUILTIN_AVATARS[avatarCategory];
  const avatarInput = useRef<HTMLInputElement | null>(null);

  const [skills, setSkills] = useState<Skill[]>([]);
  const [secrets, setSecrets] = useState<Secret[]>([]);
  const [models, setModels] = useState<string[]>([]);
  const [cacheStats, setCacheStats] = useState<{entries: number; hits: number} | null>(null);
  const [cacheBusy, setCacheBusy] = useState(false);
  const [cacheTick, setCacheTick] = useState(0);

  const [toolsState, setToolsState] = useState<ToolsSnapshot>({
    agentId: null,
    items: [],
    loading: false,
    error: "",
  });
  const [toolsTick, setToolsTick] = useState(0);

  const [runs, setRuns] = useState<Run[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsTick, setRunsTick] = useState(0);
  const [openRunId, setOpenRunId] = useState<string | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [eventsLoading, setEventsLoading] = useState(false);

  const [versions, setVersions] = useState<AgentVersion[]>([]);
  const [releases, setReleases] = useState<AgentRelease[]>([]);
  const [publishLoading, setPublishLoading] = useState(false);
  const [versionLabel, setVersionLabel] = useState("");
  const [busyKey, setBusyKey] = useState("");

  const [previewMessages, setPreviewMessages] = useState<PreviewMessage[]>([]);
  const [previewInput, setPreviewInput] = useState("");
  const [previewText, setPreviewText] = useState("");
  const [previewTools, setPreviewTools] = useState<string[]>([]);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const [previewTab, setPreviewTab] = useState<"preview" | "runs">("preview");
  const previewConversation = useRef<string | null>(null);
  const previewToolsRef = useRef<string[]>([]);
  const previewScroll = useRef<HTMLDivElement | null>(null);

  const dirtyFields = useMemo(() => draftDiff(draft, selected), [draft, selected]);
  const dirty = dirtyFields.length > 0;
  const promptLimit = me?.system_prompt_max_chars;

  /**
   * 手里的工具清单是不是**当前 Agent** 的？
   *
   * 不是的话（还在查、或查的是上一个 Agent）就不能拿去渲染：图上的「N 个已放行」
   * 会被读成当前 Agent 的授权。查失败也要说出来，而不是画成 0 个。
   */
  const toolsBelongToSelected = !!selected && toolsState.agentId === selected.id;
  const toolsGraphState: CompositionToolsState = !toolsBelongToSelected
    ? "loading"
    : toolsState.error
      ? "error"
      : "ready";

  /** 切换 Agent 的唯一入口：URL 参数与全局 activeAgent 一起改，聊天页/侧栏保持一致。 */
  function selectAgent(id: string) {
    setParams({agent: id}, {replace: true});
    setActive(id);
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: agents 变化后需重算「可右翻」状态
  useLayoutEffect(() => {
    const list = agentListRef.current;
    if (!list) return;
    const sync = () => setCanPageRight(list.scrollWidth - list.clientWidth - list.scrollLeft > 1);
    sync();
    list.addEventListener("scroll", sync, {passive: true});
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(sync);
    if (observer) observer.observe(list);
    else window.addEventListener("resize", sync);
    return () => {
      list.removeEventListener("scroll", sync);
      observer?.disconnect();
      window.removeEventListener("resize", sync);
    };
  }, [agents]);

  function pageAgentsRight() {
    const list = agentListRef.current;
    if (!list) return;
    const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth";
    list.scrollBy({left: list.clientWidth, behavior});
  }

  // 新建的 Agent 会插到轨道最前，但轨道可能已经滚到别处：
  // 选中项一变就把它滚进视野，否则「排在最前面」的那个反而看不见。
  useLayoutEffect(() => {
    const list = agentListRef.current;
    const index = agents.findIndex((item) => item.id === selected?.id);
    const chip = index >= 0 ? (list?.children[index] as HTMLElement | undefined) : undefined;
    if (!list || !chip) return;
    const listRect = list.getBoundingClientRect();
    const chipRect = chip.getBoundingClientRect();
    if (chipRect.left < listRect.left) list.scrollLeft += chipRect.left - listRect.left - 8;
    else if (chipRect.right > listRect.right) list.scrollLeft += chipRect.right - listRect.right + 8;
  }, [selected?.id, agents]);

  // Keep the selected agent and its draft in sync before the toolbar is painted.
  // biome-ignore lint/correctness/useExhaustiveDependencies: 只按 id/updated_at 重置草稿；依赖整个对象会覆盖未保存的编辑
  useLayoutEffect(() => {
    setDraft(draftFromAgent(selected));
    setFormError("");
  }, [selected?.id, selected?.updated_at]);

  useEffect(() => {
    let stale = false;
    api
      .skills(0, 200)
      .then((page) => {
        if (!stale) setSkills(page.items);
      })
      .catch(() => undefined);
    api
      .secrets()
      .then((items) => {
        if (!stale) setSecrets(items);
      })
      .catch(() => undefined);
    api
      .enabledModels()
      .then((result) => {
        if (!stale) setModels(result.models);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, []);

  // 缓存统计只在「模型与提示词」分区取；清空或保存后刷新。
  // biome-ignore lint/correctness/useExhaustiveDependencies: cacheTick 与 updated_at 是缓存统计刷新信号，按 id 取数
  useEffect(() => {
    if (section !== "prompt" || !selected) return;
    let stale = false;
    api
      .semanticCacheStats(selected.id)
      .then((stats) => {
        if (!stale) setCacheStats(stats);
      })
      .catch(() => {
        /* 缓存统计是可选能力，失败不阻塞编辑 */
      });
    return () => {
      stale = true;
    };
  }, [section, selected?.id, selected?.updated_at, cacheTick]);

  // 工具清单按需加载：工具分区与组成图都要用；其余入口不需要。
  // biome-ignore lint/correctness/useExhaustiveDependencies: toolsTick 与目录权限变化时重取工具清单
  useEffect(() => {
    if ((section !== "tools" && section !== "graph") || !selected) return;
    let stale = false;
    const agentId = selected.id;
    setToolsState((prev) => ({...prev, loading: true, error: ""}));
    api
      .agentTools(agentId)
      .then((page) => {
        if (stale) return;
        setToolsState({agentId, items: page.items, loading: false, error: ""});
      })
      .catch((error) => {
        if (stale) return;
        setToolsState({
          agentId,
          items: [],
          loading: false,
          error: error instanceof Error ? error.message : String(error),
        });
        handleError(error);
      })
      .finally(() => {
        if (!stale) setToolsState((prev) => ({...prev, loading: false}));
      });
    return () => {
      stale = true;
    };
  }, [
    section,
    selected?.id,
    selected?.directory_guard_enabled,
    selected?.local_directory_access,
    toolsTick,
    handleError,
  ]);

  // 运行记录同理：切到「最近运行」页签才查。
  // biome-ignore lint/correctness/useExhaustiveDependencies: runsTick 是运行列表刷新信号，按 id 取数
  useEffect(() => {
    if (previewTab !== "runs" || !selected) {
      setRuns([]);
      return;
    }
    let stale = false;
    setRunsLoading(true);
    api
      .runs({agent_id: selected.id, limit: 8})
      .then((page) => {
        if (!stale) setRuns(page.items);
      })
      .catch((error) => {
        if (!stale) handleError(error);
      })
      .finally(() => {
        if (!stale) setRunsLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [previewTab, selected?.id, runsTick, handleError]);

  const refreshReleases = useCallback(async (agentId: string) => {
    const [versionList, releaseList] = await Promise.all([
      api.agentVersions(agentId),
      api.agentReleases(agentId, true),
    ]);
    setVersions(versionList);
    setReleases(releaseList);
  }, []);

  // 发布信息按 Agent id 取；把 id 先提出来，effect 就不必捕获整个 selected 对象。
  const publishAgentId = selected?.id;
  useEffect(() => {
    if (section !== "publish" || !publishAgentId) return;
    let stale = false;
    setPublishLoading(true);
    refreshReleases(publishAgentId)
      .catch((error) => {
        if (!stale) handleError(error);
      })
      .finally(() => {
        if (!stale) setPublishLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [section, publishAgentId, refreshReleases, handleError]);

  // 切换 Agent 时预览与运行详情都失效：旧对话属于旧 Agent，留着只会误读。
  // biome-ignore lint/correctness/useExhaustiveDependencies: 切换 Agent 时清空预览，id 本身就是触发信号
  useEffect(() => {
    previewConversation.current = null;
    previewToolsRef.current = [];
    setPreviewMessages([]);
    setPreviewInput("");
    setPreviewText("");
    setPreviewTools([]);
    setPreviewError("");
    setOpenRunId(null);
    setEvents([]);
    setVersionLabel("");
  }, [selected?.id]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: 预览消息变化时贴底，效果体内无需读取
  useEffect(() => {
    const node = previewScroll.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [previewMessages, previewText]);

  function updateDraft(patch: Partial<StudioDraft>) {
    setFormError("");
    setDraft((current) => ({...current, ...patch}));
  }

  function toggleSkill(name: string, checked: boolean) {
    updateDraft({
      skill_names: checked ? [...draft.skill_names, name] : draft.skill_names.filter((item) => item !== name),
    });
  }

  function updateQuickPrompt(index: number, patch: Partial<QuickPrompt>) {
    updateDraft({
      quick_prompts: draft.quick_prompts.map((item, itemIndex) =>
        itemIndex === index ? {...item, ...patch} : item,
      ),
    });
  }

  function addQuickPrompt() {
    if (draft.quick_prompts.length >= MAX_QUICK_PROMPTS) return;
    updateDraft({quick_prompts: [...draft.quick_prompts, {title: "", prompt: ""}]});
  }

  function removeQuickPrompt(index: number) {
    updateDraft({quick_prompts: draft.quick_prompts.filter((_, itemIndex) => itemIndex !== index)});
  }

  /** 头像走独立接口（multipart），和配置保存无关；成功后直接写回 workspace。 */
  async function uploadAvatar(file: File | (() => Promise<File>)) {
    if (!selected || !canWrite || avatarBusy) return;
    setAvatarBusy(true);
    try {
      const saved = await api.uploadAgentAvatar(
        selected.id,
        typeof file === "function" ? await file() : file,
      );
      upsert(saved);
      setAvatarPickerAgentId(null);
      message.success(t("头像已更新。"));
    } catch (error) {
      handleError(error);
    } finally {
      setAvatarBusy(false);
    }
  }

  async function removeAvatar() {
    if (!selected) return;
    setAvatarBusy(true);
    try {
      await api.deleteAgentAvatar(selected.id);
      upsert({...selected, avatar_sha256: null, avatar_content_type: null, avatar_updated_at: null});
      message.success(t("头像已移除。"));
    } catch (error) {
      handleError(error);
    } finally {
      setAvatarBusy(false);
    }
  }

  async function clearCache() {
    if (!selected) return;
    setCacheBusy(true);
    try {
      await api.clearSemanticCache(selected.id);
      message.success(t("语义缓存已清空。"));
      setCacheTick((tick) => tick + 1);
    } catch (error) {
      handleError(error);
    } finally {
      setCacheBusy(false);
    }
  }

  async function save(): Promise<boolean> {
    if (!selected || !canWrite) return false;
    if (!draft.name.trim()) {
      setFormError(t("请填写名称"));
      return false;
    }
    if (!draft.model.trim()) {
      setFormError(t("请填写模型名"));
      return false;
    }
    if (!draft.system_prompt.trim()) {
      setFormError(t("请填写系统提示词"));
      return false;
    }
    if (promptLimit && draft.system_prompt.length > promptLimit) {
      setFormError(`${t("系统提示词")} · ${t("上限 {0} 字符。", String(promptLimit))}`);
      return false;
    }
    if (draft.skill_names.length > MAX_SKILLS) {
      setFormError(t("每个 Agent 最多绑定 20 个技能。"));
      return false;
    }
    // 只保存标题和内容都填了的快捷提示；半截行既不能展示也没法发给模型，
    // 存进去只会让聊天空态出现一个点不动的按钮。
    const quickPrompts = draft.quick_prompts
      .map((item) => ({...item, title: item.title.trim(), prompt: item.prompt.trim()}))
      .filter((item) => item.title || item.prompt);
    if (quickPrompts.some((item) => !item.title || !item.prompt)) {
      setFormError(t("快捷提示的标题和内容都要填写，或者整条删除。"));
      return false;
    }
    if (quickPrompts.length > MAX_QUICK_PROMPTS) {
      setFormError(t("每个 Agent 最多 {0} 条快捷提示。", String(MAX_QUICK_PROMPTS)));
      return false;
    }
    setFormError("");
    setSaving(true);
    try {
      const saved = await api.updateAgent(selected.id, {
        name: draft.name.trim(),
        description: draft.description.trim() || null,
        model: draft.model.trim(),
        system_prompt: draft.system_prompt,
        skill_names: draft.skill_names,
        secret_names: draft.secret_names,
        welcome_message: draft.welcome_message.trim() || null,
        quick_prompts: quickPrompts,
        semantic_cache_enabled: draft.semantic_cache_enabled,
        directory_guard_enabled: draft.directory_guard_enabled,
        local_directory_access: draft.local_directory_access,
      });
      upsert(saved);
      setDraft(draftFromAgent(saved));
      message.success(t("配置已保存，右侧预览从现在起使用新配置。"));
      return true;
    } catch (error) {
      handleError(error);
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function createAgent() {
    const name = newName?.trim();
    if (!name || creating) return;
    setCreating(true);
    try {
      const created = await useWorkspace.getState().create(name);
      if (created) {
        setNewName(null);
        selectAgent(created.id);
        setSection("identity");
      }
    } finally {
      setCreating(false);
    }
  }

  function resetPreview() {
    previewConversation.current = null;
    previewToolsRef.current = [];
    setPreviewMessages([]);
    setPreviewText("");
    setPreviewTools([]);
    setPreviewError("");
  }

  async function sendPreview() {
    const content = previewInput.trim();
    if (!content || !selected || previewBusy) return;
    if (dirty) {
      setPreviewError(t("有未保存改动：预览会使用已保存的配置。"));
    } else setPreviewError("");
    const userMessage: PreviewMessage = {id: `local-user-${Date.now()}`, role: "user", content};
    setPreviewMessages((items) => [...items, userMessage]);
    setPreviewInput("");
    setPreviewText("");
    setPreviewTools([]);
    previewToolsRef.current = [];
    setPreviewBusy(true);
    try {
      if (!previewConversation.current) {
        const conversation = await api.createConversation(selected.id, "craft");
        previewConversation.current = conversation.id;
      }
      await sendMessageStream(previewConversation.current, content, {
        onDelta: (text) => setPreviewText((current) => current + text),
        onToolCall: (tool) => {
          previewToolsRef.current = [...previewToolsRef.current, tool];
          setPreviewTools(previewToolsRef.current);
        },
        onToolResult: (tool, status) => {
          previewToolsRef.current = [...previewToolsRef.current, `${tool}:${status}`];
          setPreviewTools(previewToolsRef.current);
        },
        onCompleted: (payload) => {
          setPreviewMessages((items) => [
            ...items,
            {
              id: payload.assistant_message.id,
              role: "assistant",
              content: payload.assistant_message.content,
              tools: previewToolsRef.current.length ? [...previewToolsRef.current] : undefined,
            },
          ]);
          setRunsTick((tick) => tick + 1);
        },
        onApprovalRequired: (_approvalId, tool) => {
          setPreviewError(t("工具 {0} 需要人工审批，可在「审批」页处理后继续。", tool));
        },
        onError: (code, detail) => {
          setPreviewError(`${code}: ${detail}`);
        },
      });
    } catch (error) {
      handleError(error);
    } finally {
      setPreviewBusy(false);
      setPreviewText("");
    }
  }

  async function openRun(runId: string) {
    setOpenRunId(runId);
    setEvents([]);
    setEventsLoading(true);
    try {
      const page = await api.runEvents(runId);
      setEvents(page.items);
    } catch (error) {
      handleError(error);
    } finally {
      setEventsLoading(false);
    }
  }

  async function snapshot() {
    if (!selected) return;
    setBusyKey("snapshot");
    try {
      const created = await api.createAgentVersion(selected.id, versionLabel.trim() || null);
      setVersionLabel("");
      message.success(t("已存为 v{0}。", created.version));
      await refreshReleases(selected.id);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function publish(version: AgentVersion, channel: "stable" | "canary") {
    if (!selected) return;
    setBusyKey(`publish-${channel}-${version.id}`);
    try {
      await api.publishAgentRelease(selected.id, {
        version_id: version.id,
        channel,
        traffic_percent: channel === "canary" ? 10 : 0,
      });
      message.success(
        channel === "stable"
          ? t("已发布 v{0} 为稳定版。", version.version)
          : t("已创建 v{0} 的灰度（10%）。", version.version),
      );
      await refreshReleases(selected.id);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function setTraffic(release: AgentRelease, percent: number) {
    if (!selected) return;
    setBusyKey(`traffic-${release.id}`);
    try {
      await api.updateAgentReleaseTraffic(selected.id, release.id, percent);
      message.success(t("灰度比例已调整为 {0}%。", percent));
      await refreshReleases(selected.id);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function promote(release: AgentRelease) {
    if (!selected) return;
    setBusyKey(`promote-${release.id}`);
    try {
      await api.promoteAgentRelease(selected.id, release.id);
      message.success(t("v{0} 已转正，全量生效。", release.version));
      await refreshReleases(selected.id);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function archive(release: AgentRelease) {
    if (!selected) return;
    setBusyKey(`archive-${release.id}`);
    try {
      await api.archiveAgentRelease(selected.id, release.id);
      message.success(t("已撤回 v{0} 的灰度。", release.version));
      await refreshReleases(selected.id);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  const activeStable = releases.find((item) => item.channel === "stable" && item.status === "active");

  if (!agents.length) {
    return (
      <div className="workspace-page">
        <Card title={t("Agent Studio")}>
          <Empty description={t("还没有 Agent。先创建一个，再进 Studio 调配置。")} />
          <Space style={{marginTop: 16}}>
            <Button type="primary" disabled={!canWrite} onClick={() => setNewName("")}>
              {t("新建 Agent")}
            </Button>
            <Link to="/agents">
              <Button>{t("从模板创建")}</Button>
            </Link>
          </Space>
        </Card>
        <NewAgentDialog
          name={newName}
          creating={creating}
          canWrite={canWrite}
          onChange={setNewName}
          onCancel={() => setNewName(null)}
          onSubmit={() => void createAgent()}
        />
      </div>
    );
  }

  return (
    <div className={`studio${section === "graph" || section === "orchestration" ? " is-wide" : ""}`}>
      <aside className="studio-rail" aria-label={t("Agent 列表")}>
        <div className="studio-agent-list" ref={agentListRef}>
          {agents.map((agent) => (
            <ShadButton
              type="button"
              key={agent.id}
              className={`studio-agent${selected?.id === agent.id ? " is-active" : ""}`}
              aria-pressed={selected?.id === agent.id}
              onClick={() => selectAgent(agent.id)}
            >
              <AgentAvatar agent={agent} size={32} shape="square" />
              <span className="studio-agent-copy">
                <strong>{agent.name}</strong>
                <small>{agent.model}</small>
              </span>
            </ShadButton>
          ))}
        </div>
        <button
          type="button"
          className="studio-agent-next"
          disabled={!canPageRight}
          aria-label={t("下一页")}
          title={t("下一页")}
          onClick={pageAgentsRight}
        >
          <ChevronRight size={18} aria-hidden="true" />
        </button>
        <div className="studio-rail-foot">
          <Link to="/agents" className="studio-link">
            {t("Agent 管理")}
          </Link>
          <Link to="/tools" className="studio-link">
            {t("工具与策略")}
          </Link>
        </div>
      </aside>

      <section className="studio-editor" aria-label={t("配置")}>
        <header className="studio-editor-head">
          <nav className="studio-sections" aria-label={t("配置分区")}>
            {SECTIONS.map(({key, label, icon: Icon}) => (
              <ShadButton
                type="button"
                key={key}
                className={section === key ? "is-active" : ""}
                aria-current={section === key ? "page" : undefined}
                onClick={() => setSection(key)}
              >
                <Icon size={14} aria-hidden="true" className="studio-tab-icon" />
                {t(label)}
              </ShadButton>
            ))}
          </nav>
          <Space className="studio-save-actions" wrap>
            {dirty ? (
              <Tag color="warning">{t("未保存：{0}", dirtyFields.join("、"))}</Tag>
            ) : (
              <Tag color="success">{t("已保存")}</Tag>
            )}
            <Button
              size="small"
              icon={<RefreshCw size={15} className="studio-action-icon" />}
              disabled={!canWrite || !dirty || saving}
              onClick={() => {
                setDraft(draftFromAgent(selected));
                setFormError("");
              }}
            >
              {t("还原")}
            </Button>
            <Button
              size="small"
              type="primary"
              icon={<Save size={15} className="studio-action-icon" />}
              loading={saving}
              disabled={!canWrite || !dirty}
              onClick={() => void save()}
            >
              {t("保存")}
            </Button>
          </Space>
        </header>

        {!canWrite && (
          <Alert
            type="info"
            showIcon
            style={{margin: "12px 20px 0"}}
            message={t("当前角色只能查看配置，编辑需要 write:agents 权限。")}
          />
        )}

        {section === "graph" ? (
          <div className="studio-graph">
            <div className="studio-graph-head">
              <div className="studio-graph-title">
                <h3>{t("Agent 组成图")}</h3>
                <Tooltip
                  title={
                    <>
                      <div>{t("只读关系图：看清这个 Agent 引用了什么；点节点跳到对应分区修改。")}</div>
                      <div>
                        {t(
                          "边 = Agent 引用 / 启用这一项；点节点跳到对应分区。图读当前草稿，工具来自已保存策略。",
                        )}
                      </div>
                    </>
                  }
                >
                  <button type="button" className="studio-graph-help" aria-label={t("Agent 由什么组成")}>
                    <CircleHelp size={16} aria-hidden="true" />
                  </button>
                </Tooltip>
              </div>
              <Button
                size="small"
                icon={<RefreshCw size={14} />}
                loading={toolsState.loading}
                onClick={() => setToolsTick((tick) => tick + 1)}
              >
                {t("刷新工具")}
              </Button>
            </div>
            <Suspense
              fallback={
                <div className="studio-loading">
                  <Spin />
                </div>
              }
            >
              {selected && (
                <AgentCompositionGraph
                  agent={selected}
                  draft={draft}
                  tools={toolsBelongToSelected ? toolsState.items : []}
                  toolsState={toolsGraphState}
                  onOpenSection={(next) => setSection(next as SectionKey)}
                />
              )}
            </Suspense>
          </div>
        ) : section === "orchestration" ? (
          <div className="studio-embed">
            <Suspense
              fallback={
                <div className="studio-loading">
                  <Spin />
                </div>
              }
            >
              <WorkflowsPanel
                key={selected?.id ?? "none"}
                agents={agents}
                agentFilter={selected}
                embedded
                onError={handleError}
              />
            </Suspense>
          </div>
        ) : (
          <div className="studio-form">
            {formError && <Alert type="error" showIcon message={formError} />}

            {section === "identity" && (
              <>
                <Field
                  label={t("头像")}
                  extra={
                    <small className="muted">
                      {t("PNG / JPEG / WebP，不超过 256 KB；没有头像时用 DiceBear 生成。")}
                    </small>
                  }
                >
                  <div className="studio-avatar-row">
                    {selected && <AgentAvatar agent={selected} size={64} shape="square" />}
                    <ShadInput
                      ref={avatarInput}
                      hidden
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      aria-label={t("上传头像")}
                      disabled={!canWrite || avatarBusy}
                      onChange={(event) => {
                        const file = event.target.files?.[0];
                        event.target.value = "";
                        if (file) void uploadAvatar(file);
                      }}
                    />
                    <Button
                      disabled={!canWrite || avatarBusy}
                      loading={avatarBusy}
                      onClick={() => avatarInput.current?.click()}
                    >
                      {t("上传头像")}
                    </Button>
                    <Button
                      disabled={!selected || !canWrite || avatarBusy}
                      aria-expanded={Boolean(selected && avatarPickerAgentId === selected.id)}
                      onClick={() =>
                        setAvatarPickerAgentId(
                          avatarPickerAgentId === selected?.id ? null : (selected?.id ?? null),
                        )
                      }
                    >
                      {t("选择内置头像")}
                    </Button>
                    {selected?.avatar_sha256 && (
                      <Button danger disabled={!canWrite || avatarBusy} onClick={() => void removeAvatar()}>
                        {t("移除")}
                      </Button>
                    )}
                  </div>
                  {selected && avatarPickerAgentId === selected.id && (
                    <div className="studio-avatar-presets" role="group" aria-label={t("选择内置头像")}>
                      <small className="muted">{t("点击头像立即应用。")}</small>
                      <Space wrap>
                        {BUILTIN_AVATAR_CATEGORIES.map((category) => (
                          <Button
                            key={category}
                            size="small"
                            type={category === avatarCategory ? "primary" : "default"}
                            aria-pressed={category === avatarCategory}
                            onClick={() => setAvatarCategory(category)}
                          >
                            {t(category)}
                          </Button>
                        ))}
                      </Space>
                      <div key={avatarCategory} className="studio-avatar-options">
                        {avatarPresets.map((preset, index) => (
                          <Button
                            key={preset}
                            type="text"
                            className="studio-avatar-option"
                            disabled={!canWrite || avatarBusy}
                            aria-label={avatarCategory === "机器人" ? t("内置头像 {0}", index + 1) : preset}
                            onClick={() => void uploadAvatar(() => builtinAvatarFile(preset))}
                          >
                            <BuiltinAvatar preset={preset} size={44} shape="square" />
                          </Button>
                        ))}
                      </div>
                    </div>
                  )}
                </Field>
                <Field label={t("名称")}>
                  <Input
                    maxLength={120}
                    value={draft.name}
                    disabled={!canWrite}
                    onChange={(event) => updateDraft({name: event.target.value})}
                  />
                </Field>
                <Field label={t("描述")}>
                  <Input.TextArea
                    rows={3}
                    maxLength={2000}
                    value={draft.description}
                    disabled={!canWrite}
                    onChange={(event) => updateDraft({description: event.target.value})}
                  />
                </Field>
                <Field
                  label={t("欢迎语")}
                  extra={
                    <small className="muted">
                      {t("聊天空态展示在 Agent 名字下面的一句话，留空则不显示。")}
                    </small>
                  }
                >
                  <Input.TextArea
                    rows={2}
                    maxLength={4000}
                    value={draft.welcome_message}
                    disabled={!canWrite}
                    placeholder={t("例如：把需求丢给我，我帮你拆成可执行的任务。")}
                    onChange={(event) => updateDraft({welcome_message: event.target.value})}
                  />
                </Field>
                <Field
                  label={t("快捷提示")}
                  extra={
                    <small className="muted">
                      {t(
                        "最多 {0} 条：聊天空态渲染成可点的起始问题，点击后填入输入框。",
                        String(MAX_QUICK_PROMPTS),
                      )}
                    </small>
                  }
                >
                  <div className="studio-quick-list">
                    {draft.quick_prompts.map((item, index) => (
                      <div className="studio-quick-row" key={index}>
                        <Input
                          value={item.title}
                          maxLength={80}
                          disabled={!canWrite}
                          aria-label={`${t("快捷提示标题")} ${index + 1}`}
                          placeholder={t("标题，例如：拆解需求")}
                          onChange={(event) => updateQuickPrompt(index, {title: event.target.value})}
                        />
                        <Input
                          value={item.prompt}
                          maxLength={2000}
                          disabled={!canWrite}
                          aria-label={`${t("快捷提示内容")} ${index + 1}`}
                          placeholder={t("完整提示词，可含 {{变量}}")}
                          onChange={(event) => updateQuickPrompt(index, {prompt: event.target.value})}
                        />
                        <Button
                          type="text"
                          danger
                          icon={<Trash2 size={15} />}
                          disabled={!canWrite}
                          aria-label={`${t("删除快捷提示")} ${index + 1}`}
                          onClick={() => removeQuickPrompt(index)}
                        />
                      </div>
                    ))}
                    <Button
                      size="small"
                      icon={<Plus size={14} />}
                      disabled={!canWrite || draft.quick_prompts.length >= MAX_QUICK_PROMPTS}
                      onClick={addQuickPrompt}
                    >
                      {t("添加快捷提示")}
                    </Button>
                  </div>
                </Field>
                <Field
                  label={t("Agent ID")}
                  extra={
                    <small className="muted">{t("ID 用于 API、SDK 与渠道绑定，创建后不可修改。")}</small>
                  }
                >
                  <Input value={selected?.id ?? ""} readOnly />
                </Field>
                <div className="studio-meta-grid">
                  <div>
                    <span>{t("创建时间")}</span>
                    <b>{selected ? time(selected.created_at, language) : "—"}</b>
                  </div>
                  <div>
                    <span>{t("更新时间")}</span>
                    <b>{selected ? time(selected.updated_at, language) : "—"}</b>
                  </div>
                  <div>
                    <span>{t("头像")}</span>
                    <b>{selected?.avatar_sha256 ? t("自定义") : t("DiceBear 回退")}</b>
                  </div>
                </div>
                <Typography.Paragraph type="secondary">
                  {t(
                    "头像、欢迎语与快捷提示属于呈现层：改完保存即生效，但不进版本快照，回滚配置不会把它们带回旧状态。",
                  )}
                </Typography.Paragraph>
              </>
            )}

            {section === "prompt" && (
              <>
                <Field
                  label={t("模型")}
                  extra={
                    <small className="muted">{t("列表来自组织模型目录；也可以直接输入模型 id。")}</small>
                  }
                >
                  <AutoComplete
                    options={models.map((model) => ({value: model}))}
                    value={draft.model}
                    onChange={(value) => updateDraft({model: value})}
                    disabled={!canWrite}
                    placeholder={t("选择模型或直接输入")}
                  />
                </Field>
                <Field
                  label={t("系统提示词")}
                  extra={
                    <small className="muted">
                      {t("技能指令在运行时追加在这里的内容之后。")}
                      {promptLimit ? ` ${t("上限 {0} 字符。", String(promptLimit))}` : ""}
                    </small>
                  }
                >
                  <Suspense fallback={<Spin />}>
                    <PromptMarkdownEditor
                      key={selected?.id}
                      value={draft.system_prompt}
                      readOnly={!canWrite}
                      onChange={(value) => updateDraft({system_prompt: value})}
                    />
                  </Suspense>
                  <small className="muted">
                    {draft.system_prompt.length}
                    {promptLimit ? ` / ${promptLimit}` : ""}
                  </small>
                </Field>
                <Field
                  label={t("语义缓存")}
                  extra={
                    <small className="muted">
                      {t(
                        "只缓存无工具、无记忆、无附件的确定性问答；命中时直接用旧回答，不再调模型。默认关闭。",
                      )}
                    </small>
                  }
                >
                  <div className="studio-cache-row">
                    <Switch
                      checked={draft.semantic_cache_enabled}
                      disabled={!canWrite}
                      checkedChildren={t("开")}
                      unCheckedChildren={t("关")}
                      onChange={(checked) => updateDraft({semantic_cache_enabled: checked})}
                    />
                    {cacheStats && (
                      <span className="muted">
                        {t("缓存 {0} 条 · 命中 {1} 次", cacheStats.entries, cacheStats.hits)}
                      </span>
                    )}
                    {cacheStats && cacheStats.entries > 0 && (
                      <Button
                        size="small"
                        danger
                        loading={cacheBusy}
                        disabled={!canWrite}
                        onClick={() => void clearCache()}
                      >
                        {t("清空缓存")}
                      </Button>
                    )}
                  </div>
                </Field>
              </>
            )}

            {section === "capabilities" && (
              <>
                <Field
                  label={t("技能绑定")}
                  extra={
                    <small className="muted">
                      {t("最多 20 个，运行时逐个追加到系统提示词后面；缺失或停用的技能会被跳过。")}
                    </small>
                  }
                >
                  {skills.length ? (
                    <div className="ui-checkbox-group studio-skill-options">
                      {skills.map((skill) => (
                        <div className="studio-skill-option" key={skill.name}>
                          <Checkbox
                            checked={draft.skill_names.includes(skill.name)}
                            disabled={!canWrite || !skill.enabled}
                            onChange={(event) => toggleSkill(skill.name, event.target.checked)}
                          >
                            {skill.name}
                            {!skill.enabled && (
                              <Typography.Text type="secondary"> · {t("已停用")}</Typography.Text>
                            )}
                          </Checkbox>
                          <Tooltip title={skill.description.trim() || t("此技能暂无说明")}>
                            <button
                              type="button"
                              className="studio-skill-help"
                              aria-label={t("查看技能说明：{0}", skill.name)}
                            >
                              <CircleHelp size={13} aria-hidden="true" />
                            </button>
                          </Tooltip>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <Typography.Text type="secondary">
                      {t("还没有技能，可先到「技能」页导入。")}
                    </Typography.Text>
                  )}
                </Field>
                <Field
                  label={t("凭据绑定")}
                  extra={
                    <small className="muted">
                      {t("只有绑定过的凭据才能在工具参数里用 {{secret:名称}} 引用。")}
                    </small>
                  }
                >
                  <Select
                    mode="multiple"
                    allowClear
                    placeholder={t("选择凭据（可空）")}
                    value={draft.secret_names}
                    disabled={!canWrite}
                    onChange={(value) => updateDraft({secret_names: (value as string[]) ?? []})}
                    options={secrets.map((secret) => ({
                      value: secret.name,
                      label: `${secret.name} · v${secret.key_version}`,
                    }))}
                  />
                </Field>
                <Alert
                  type="info"
                  showIcon
                  message={t("凭据本身在「凭据」页维护；这里只决定这个 Agent 能引用哪些。")}
                />
              </>
            )}

            {section === "tools" && (
              <>
                <Field
                  label={t("本地目录权限")}
                  extra={
                    <small className="muted">
                      {t("适用于桌面内置服务。更换目录后，请先保存为禁止访问，再重新授权。")}
                    </small>
                  }
                >
                  <Select
                    value={draft.local_directory_access}
                    style={{maxWidth: 280}}
                    disabled={!canWrite || !me?.permissions.includes("write:policy")}
                    aria-label={t("本地目录权限")}
                    options={[
                      {value: "deny", label: t("禁止访问")},
                      {value: "read", label: t("只读")},
                      {value: "edit", label: t("允许新建和修改")},
                    ]}
                    onChange={(value) => {
                      if (value === "deny" || value === "read" || value === "edit")
                        updateDraft({local_directory_access: value});
                    }}
                  />
                </Field>
                <Field
                  label={t("目录隔离")}
                  extra={
                    <small className="muted">
                      {t("开启后，未接入目录隔离的工具会被拦截。此开关只限制作业权限。")}
                    </small>
                  }
                >
                  <Switch
                    checked={draft.directory_guard_enabled || draft.local_directory_access !== "deny"}
                    disabled={!canWrite || draft.local_directory_access !== "deny"}
                    aria-label={t("目录隔离")}
                    onChange={(checked) => updateDraft({directory_guard_enabled: checked})}
                  />
                </Field>
                <div className="studio-tools-head">
                  <div>
                    <h3>{t("当前可用的工具")}</h3>
                    <small className="muted">
                      {t("平台默认拒绝：这里的「已放行」来自策略规则；新增授权请到「工具与策略」。")}
                    </small>
                  </div>
                  <Button
                    size="small"
                    icon={<RefreshCw size={14} />}
                    onClick={() => setToolsTick((tick) => tick + 1)}
                  >
                    {t("刷新")}
                  </Button>
                </div>
                {!toolsBelongToSelected ? (
                  <div className="studio-loading">
                    <Spin />
                  </div>
                ) : toolsState.error ? (
                  <Alert type="error" showIcon message={t("工具清单加载失败：{0}", toolsState.error)} />
                ) : toolsState.items.length ? (
                  <div
                    className="studio-tool-list"
                    role="region"
                    aria-label={t("当前可用的工具")}
                    tabIndex={0}
                  >
                    {toolsState.items.map((tool) => (
                      <div key={tool.name} className="studio-tool">
                        <div className="studio-tool-copy">
                          <b>{tool.name}</b>
                          <small>{tool.description}</small>
                        </div>
                        <Space size={4} className="studio-tool-tags">
                          <Tag>{tool.execution_type}</Tag>
                          {tool.allowed ? (
                            <Tag color="success">{t("已放行")}</Tag>
                          ) : (
                            <Tag color="warning">{t("未放行")}</Tag>
                          )}
                          {!tool.enabled && <Tag>{t("已停用")}</Tag>}
                        </Space>
                      </div>
                    ))}
                  </div>
                ) : (
                  <Empty description={t("这个 Agent 还没有可用的工具。")} />
                )}
                <Typography.Paragraph type="secondary">
                  {t("模型只能提出调用请求：只有已放行的工具才会出现在它的工具清单里。")}
                </Typography.Paragraph>
              </>
            )}

            {section === "publish" && (
              <>
                <Card
                  size="small"
                  title={t("存一版")}
                  extra={<small className="muted">{t("保存后会自动存版；这里是主动存里程碑。")}</small>}
                >
                  <Space.Compact style={{width: "100%"}}>
                    <Input
                      value={versionLabel}
                      maxLength={120}
                      disabled={!canWrite}
                      onChange={(event) => setVersionLabel(event.target.value)}
                      placeholder={t("里程碑说明（可选），例如「上线前」")}
                    />
                    <Button
                      type="primary"
                      loading={busyKey === "snapshot"}
                      disabled={!canWrite}
                      onClick={() => void snapshot()}
                    >
                      {t("存一版")}
                    </Button>
                  </Space.Compact>
                </Card>

                <Card size="small" title={t("生效中的发布")} loading={publishLoading}>
                  {releases.length ? (
                    <div className="studio-release-list">
                      {releases.map((release) => (
                        <div key={release.id} className="studio-release">
                          <div className="studio-release-main">
                            <Space>
                              <Tag color={release.channel === "stable" ? "success" : "warning"}>
                                {release.channel === "stable" ? t("稳定版") : t("灰度")}
                              </Tag>
                              <b>v{release.version}</b>
                              {release.label && <span className="muted">{release.label}</span>}
                              {release.status !== "active" && <Tag>{t("已归档")}</Tag>}
                            </Space>
                            {release.channel === "canary" && release.status === "active" ? (
                              <div className="studio-traffic">
                                <Slider
                                  min={0}
                                  max={99}
                                  defaultValue={release.traffic_percent}
                                  key={`${release.id}-${release.traffic_percent}`}
                                  disabled={!canWrite || busyKey === `traffic-${release.id}`}
                                  onAfterChange={(value) => void setTraffic(release, value)}
                                />
                                <small className="muted">
                                  {t(
                                    "灰度 {0}% · 同一会话按 conversation_id 稳定分流",
                                    release.traffic_percent,
                                  )}
                                </small>
                              </div>
                            ) : (
                              <small className="muted">{t("全量流量")}</small>
                            )}
                          </div>
                          {release.channel === "canary" && release.status === "active" && (
                            <Space>
                              <Button
                                size="small"
                                type="primary"
                                disabled={!canWrite}
                                loading={busyKey === `promote-${release.id}`}
                                onClick={() => void promote(release)}
                              >
                                {t("转正")}
                              </Button>
                              <Button
                                size="small"
                                danger
                                disabled={!canWrite}
                                loading={busyKey === `archive-${release.id}`}
                                onClick={() => void archive(release)}
                              >
                                {t("撤回")}
                              </Button>
                            </Space>
                          )}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <Typography.Text type="secondary">
                      {t("还没有发布。先存一版，再把某一版发布为稳定版。")}
                    </Typography.Text>
                  )}
                </Card>

                <Card size="small" title={t("版本历史")} loading={publishLoading}>
                  {versions.length ? (
                    <div className="studio-version-list">
                      {versions.map((version) => (
                        <div key={version.id} className="studio-version">
                          <div>
                            <Space>
                              <b>v{version.version}</b>
                              <Tag color={version.source === "manual" ? "blue" : "default"}>
                                {version.source === "manual" ? t("手动存档") : t("自动存档")}
                              </Tag>
                              {version.is_current && <Tag color="success">{t("生效中")}</Tag>}
                              {version.label && <span>{version.label}</span>}
                            </Space>
                            <small className="muted">
                              {time(version.created_at, language)}
                              {version.changed.length > 0 &&
                                ` · ${t("改动：{0}", version.changed.join(", "))}`}
                            </small>
                          </div>
                          <Space>
                            <Button
                              size="small"
                              disabled={!canWrite}
                              loading={busyKey === `publish-stable-${version.id}`}
                              onClick={() => void publish(version, "stable")}
                            >
                              {t("发布")}
                            </Button>
                            <Button
                              size="small"
                              disabled={!canWrite || !activeStable}
                              loading={busyKey === `publish-canary-${version.id}`}
                              onClick={() => void publish(version, "canary")}
                            >
                              {t("灰度")}
                            </Button>
                          </Space>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <Typography.Text type="secondary">{t("还没有版本记录。")}</Typography.Text>
                  )}
                </Card>
                <Typography.Paragraph type="secondary">
                  {t(
                    "发布之后线上以发布快照为准，而不是 agents 表的当前值；回滚只恢复名称、描述、系统提示词、模型与技能。",
                  )}
                </Typography.Paragraph>
              </>
            )}
          </div>
        )}
      </section>

      <aside
        className={`studio-preview${previewTab === "runs" ? " is-runs" : ""}`}
        aria-label={t("预览与运行")}
      >
        <header className="studio-preview-head">
          <div className="studio-preview-tabs" role="tablist">
            <ShadButton
              type="button"
              role="tab"
              aria-selected={previewTab === "preview"}
              className={previewTab === "preview" ? "is-active" : ""}
              onClick={() => setPreviewTab("preview")}
            >
              <MessageSquareText size={15} aria-hidden="true" />
              {t("预览")}
            </ShadButton>
            <ShadButton
              type="button"
              role="tab"
              aria-selected={previewTab === "runs"}
              className={previewTab === "runs" ? "is-active" : ""}
              onClick={() => setPreviewTab("runs")}
            >
              <History size={15} aria-hidden="true" />
              {t("最近运行")}
            </ShadButton>
          </div>
          {previewTab === "preview" ? (
            <Button size="small" type="text" onClick={resetPreview} disabled={previewBusy}>
              {t("新会话")}
            </Button>
          ) : (
            <Button
              size="small"
              type="text"
              icon={<RefreshCw size={14} />}
              onClick={() => setRunsTick((tick) => tick + 1)}
            >
              {t("刷新")}
            </Button>
          )}
        </header>

        {previewTab === "preview" ? (
          <>
            <div className="studio-preview-body" ref={previewScroll}>
              {dirty && (
                <div className="studio-preview-warning" role="status">
                  <Alert type="warning" showIcon message={t("配置未保存：预览仍使用已保存的配置。")} />
                </div>
              )}
              {!previewMessages.length && !previewBusy && (
                <div className="studio-preview-empty">
                  <Rocket size={22} aria-hidden="true" />
                  <b>{t("用真实运行验证配置")}</b>
                  {selected?.welcome_message && (
                    <small className="studio-preview-welcome">{selected.welcome_message}</small>
                  )}
                  <small>{t("发送一条消息，这次运行会和线上一样走模型、技能、工具与策略。")}</small>
                  {selected?.quick_prompts?.slice(0, 3).map((item, index) => (
                    <ShadButton
                      type="button"
                      key={`${item.title}-${index}`}
                      className="studio-quick-prompt"
                      onClick={() => setPreviewInput(item.prompt)}
                    >
                      {item.title}
                    </ShadButton>
                  ))}
                </div>
              )}
              {previewMessages.map((item) => (
                <div key={item.id} className={`studio-message ${item.role}`}>
                  <span className="studio-message-author">
                    {item.role === "user" ? t("你") : selected?.name}
                  </span>
                  <p>{item.content}</p>
                  {item.tools?.length ? (
                    <ul className="studio-message-tools">
                      {item.tools.map((tool, index) => (
                        <li key={`${tool}-${index}`}>
                          <Wrench size={12} aria-hidden="true" />
                          {tool}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              ))}
              {previewBusy && (
                <div className="studio-message assistant is-streaming">
                  <span className="studio-message-author">{selected?.name}</span>
                  <p>{previewText || "…"}</p>
                  {previewTools.length > 0 && (
                    <ul className="studio-message-tools">
                      {previewTools.map((tool, index) => (
                        <li key={`${tool}-${index}`}>
                          <Wrench size={12} aria-hidden="true" />
                          {tool}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
              {previewError && <Alert type="warning" showIcon message={previewError} />}
            </div>
            <form
              className="studio-composer"
              onSubmit={(event) => {
                event.preventDefault();
                void sendPreview();
              }}
            >
              <div className="studio-composer-card">
                <ShadTextarea
                  value={previewInput}
                  rows={2}
                  disabled={previewBusy || !canWrite}
                  placeholder={t("输入一条消息验证这个 Agent…")}
                  aria-label={t("预览消息")}
                  onChange={(event) => setPreviewInput(event.target.value)}
                  onKeyDown={(event) => {
                    // 中文输入法选词时会用 Enter 确认候选。此时 isComposing 为 true
                    // （部分浏览器给 keyCode 229），绝不能当成「发送」——否则用户
                    // 每选一次词就发一条半截消息。
                    const native = event.nativeEvent as unknown as {isComposing?: boolean};
                    if (native.isComposing || event.keyCode === 229) return;
                    if (event.key === "Enter" && !event.shiftKey) {
                      event.preventDefault();
                      void sendPreview();
                    }
                  }}
                />
                <div className="studio-composer-actions">
                  <small className="muted">{t("Enter 发送，Shift+Enter 换行")}</small>
                  <Button
                    type="primary"
                    disabled={previewBusy || !canWrite || !previewInput.trim()}
                    loading={previewBusy}
                    aria-label={t("发送")}
                    title={t("发送")}
                    onClick={() => void sendPreview()}
                  >
                    <ArrowUp size={18} aria-hidden="true" />
                  </Button>
                </div>
              </div>
            </form>
          </>
        ) : (
          <div className="studio-runs">
            {runsLoading ? (
              <div className="studio-loading">
                <Spin />
              </div>
            ) : runs.length ? (
              <>
                <div className="studio-run-list">
                  {runs.map((run) => (
                    <ShadButton
                      type="button"
                      key={run.id}
                      className={`studio-run${openRunId === run.id ? " is-active" : ""}`}
                      onClick={() => void openRun(run.id)}
                    >
                      <span className="studio-run-main">
                        <span className="studio-run-title">
                          {statusTag(run.status)}
                          <b>{short(run.id)}</b>
                        </span>
                        <small className="muted">
                          {time(run.started_at, language)} · {t("工具 {0} 次", run.tool_calls)}
                          {" · "}
                          {run.prompt_chars}→{run.answer_chars} {t("字符")}
                        </small>
                        {run.error_code && (
                          <small className="studio-run-error">
                            {run.error_code}
                            {run.error_message ? ` · ${run.error_message}` : ""}
                          </small>
                        )}
                      </span>
                    </ShadButton>
                  ))}
                </div>
                {openRunId && (
                  <div className="studio-events">
                    <h4>{t("事件流")}</h4>
                    {eventsLoading ? (
                      <div className="studio-loading">
                        <Spin />
                      </div>
                    ) : events.length ? (
                      <ol>
                        {events.map((event) => (
                          <li key={event.id}>
                            <span className="studio-event-seq">#{event.seq}</span>
                            <b>{event.type}</b>
                            <small className="muted">{summary(event.payload)}</small>
                          </li>
                        ))}
                      </ol>
                    ) : (
                      <Empty description={t("这次运行没有事件。")} />
                    )}
                  </div>
                )}
              </>
            ) : (
              <Empty description={t("还没有运行。先在左侧预览里发一条消息。")} />
            )}
          </div>
        )}
      </aside>

      <NewAgentDialog
        name={newName}
        creating={creating}
        canWrite={canWrite}
        onChange={setNewName}
        onCancel={() => setNewName(null)}
        onSubmit={() => void createAgent()}
      />
    </div>
  );
}

function short(id: string): string {
  return id.length > 12 ? id.slice(0, 12) : id;
}

/** 事件详情只取短字段，避免把大 payload（工具结果）塞进侧栏。 */
function summary(payload: Record<string, unknown>): string {
  const entries = Object.entries(payload)
    .filter(
      ([, value]) => typeof value === "string" || typeof value === "number" || typeof value === "boolean",
    )
    .slice(0, 3);
  if (!entries.length) return "";
  return entries
    .map(([key, value]) => {
      const text = String(value);
      return `${key}=${text.length > 48 ? `${text.slice(0, 48)}…` : text}`;
    })
    .join(" · ");
}

function NewAgentDialog({
  name,
  creating,
  canWrite,
  onChange,
  onCancel,
  onSubmit,
}: {
  name: string | null;
  creating: boolean;
  canWrite: boolean;
  onChange: (value: string) => void;
  onCancel: () => void;
  onSubmit: () => void;
}) {
  const {t} = usePreferences();
  return (
    <Modal
      open={name !== null}
      title={t("新建 Agent")}
      width={400}
      onCancel={onCancel}
      maskClosable={!creating}
      closable={!creating}
      footer={
        <>
          <Button onClick={onCancel} disabled={creating}>
            {t("取消")}
          </Button>
          <Button type="primary" loading={creating} disabled={!canWrite || !name?.trim()} onClick={onSubmit}>
            {t("创建并进入 Studio")}
          </Button>
        </>
      }
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        <label htmlFor="studio-new-agent">{t("Agent 名称")}</label>
        <Input
          id="studio-new-agent"
          autoFocus
          value={name ?? ""}
          disabled={creating}
          onChange={(event) => onChange(event.target.value)}
        />
      </form>
    </Modal>
  );
}
