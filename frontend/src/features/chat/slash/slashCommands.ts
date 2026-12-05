import {api} from "../../../api";
import type {SlashCommandSpec} from "../../../types";
import {isSlashCommandText, isSlashNamePrefix} from "./slashText";

/**
 * 斜杠命令目录。
 *
 * 服务端 `/slash/commands` 是唯一真相源；这里保留一份最小内置表作为兜底——
 * 目录接口挂了不能让输入框里的斜杠菜单跟着消失（/help、/new 是纯前端动作）。
 */
const FALLBACK: SlashCommandSpec[] = [
  {
    name: "help",
    command: "/help",
    aliases: [],
    usage: "/help",
    description: "查看可用命令",
    category: "core",
    action: "client",
    handler: "help",
  },
  {
    name: "new",
    command: "/new",
    aliases: [],
    usage: "/new",
    description: "为当前 Agent 新建会话",
    category: "core",
    action: "client",
    handler: "new_chat",
  },
];

let catalog: SlashCommandSpec[] = FALLBACK;

/** 用服务端目录替换本地目录；空目录不覆盖（那说明接口返回异常）。 */
export function setSlashCatalog(commands: SlashCommandSpec[]): void {
  if (commands.length) catalog = commands;
}

/** 拉一次服务端目录；失败时保持现有目录，不向上抛。 */
export async function loadSlashCatalog(): Promise<void> {
  try {
    const {commands} = await api.listSlashCommands();
    setSlashCatalog(commands);
  } catch {
    // 目录取不到时静默降级：命令执行本身仍会给出明确错误。
  }
}

function commandName(text: string): string {
  return text.trim().split(/\s+/, 1)[0]?.toLowerCase() ?? "";
}

/** 按命令名或别名查一条命令（`/mode` 与 `plan` 都算）。 */
export function findSlashCommand(name: string): SlashCommandSpec | undefined {
  const normalized = name.trim().toLowerCase().replace(/^\//, "");
  if (!normalized) return undefined;
  return catalog.find((item) => item.name === normalized || item.aliases.includes(normalized));
}

/**
 * 整行输入是否是一条命令（可带参数）。
 *
 * 与旧版不同：`/compact now` 也算命中——参数交给命令自己解释，
 * 前端只负责把「命令段」切出来。
 */
export function matchSlashCommand(input: string): SlashCommandSpec | undefined {
  const text = input.trim();
  if (!isSlashCommandText(text)) return undefined;
  return findSlashCommand(commandName(text));
}

/** 命令后面的参数（没有就是空串）。 */
export function slashCommandArgs(input: string): string {
  const text = input.trim();
  const separator = text.search(/\s/);
  return separator < 0 ? "" : text.slice(separator).trim();
}

export function suggestSlashCommands(input: string): SlashCommandSpec[] {
  if (!isSlashNamePrefix(input)) return [];
  const prefix = input.trim().toLowerCase();
  const seen = new Set<string>();
  return catalog.filter((item) => {
    if (seen.has(item.name)) return false;
    if (!item.command.startsWith(prefix)) return false;
    seen.add(item.name);
    return true;
  });
}

/** 仅测试与目录刷新用：读当前目录（含兜底）。 */
export function currentSlashCatalog(): SlashCommandSpec[] {
  return catalog;
}

/* ------------------------------------------------------------------------- */
/* 客户端命令的落地计划                                                      */
/* ------------------------------------------------------------------------- */

export type SlashMode = "ask" | "plan" | "craft";

/**
 * 客户端命令要做什么。
 *
 * 服务端命令不在这里——它们回服务端取数据，结果落成卡片，不在浏览器里就地做。
 */
export type SlashClientPlan =
  | {kind: "help"}
  | {kind: "new"}
  | {kind: "mode"; mode: SlashMode}
  | {kind: "navigate"; path: string}
  | {kind: "invalid"; message: string};

const MODES: readonly SlashMode[] = ["ask", "plan", "craft"];

function isSlashMode(value: string): value is SlashMode {
  return (MODES as readonly string[]).includes(value);
}

/**
 * 客户端命令的落地计划（纯函数，不碰 React）。
 *
 * 返回 undefined 表示「这条输入不是客户端命令」：要么根本不是命令，
 * 要么是服务端命令（`action === "server"`）。
 */
export function planSlashCommand(input: string): SlashClientPlan | undefined {
  const spec = matchSlashCommand(input);
  if (!spec || spec.action !== "client") return undefined;
  const args = slashCommandArgs(input);
  switch (spec.handler) {
    case "help":
      return {kind: "help"};
    case "new_chat":
      return {kind: "new"};
    case "switch_mode": {
      // `/mode plan` 与别名 `/plan` 都算切模式：别名本身就是模式名。
      const candidate = (args || commandName(input).replace(/^\//, "")).toLowerCase();
      if (isSlashMode(candidate)) return {kind: "mode", mode: candidate};
      return {kind: "invalid", message: "用法：/mode <ask|plan|craft>"};
    }
    case "goto_agents":
      return {kind: "navigate", path: "/agents"};
    case "goto_skills":
      return {kind: "navigate", path: "/skills"};
    case "goto_audit":
      return {kind: "navigate", path: "/runs"};
    case "goto_usage":
      return {kind: "navigate", path: "/usage"};
    default:
      return {kind: "invalid", message: "这个命令暂不支持。"};
  }
}
