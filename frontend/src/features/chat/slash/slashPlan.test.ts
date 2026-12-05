import {afterEach, describe, expect, it} from "vitest";
import {planSlashCommand, setSlashCatalog} from "./slashCommands";
import type {SlashCommandSpec} from "../../../types";

/**
 * 客户端命令的落地计划。
 *
 * 这一层是纯函数：命令 → 「要做什么」。组件只负责执行，
 * 所以「/mode 参数不合法」这类边界能在这里直接钉住。
 */

const CATALOG: SlashCommandSpec[] = [
  {
    name: "help",
    command: "/help",
    aliases: [],
    usage: "/help",
    description: "列出全部可用命令",
    category: "core",
    action: "client",
    handler: "help",
  },
  {
    name: "new",
    command: "/new",
    aliases: [],
    usage: "/new",
    description: "新建一个会话",
    category: "core",
    action: "client",
    handler: "new_chat",
  },
  {
    name: "mode",
    command: "/mode",
    aliases: ["ask", "plan", "craft"],
    usage: "/mode <ask|plan|craft>",
    description: "切换当前会话的模式",
    category: "core",
    action: "client",
    handler: "switch_mode",
  },
  {
    name: "agent",
    command: "/agent",
    aliases: [],
    usage: "/agent",
    description: "打开 Agent 管理",
    category: "core",
    action: "client",
    handler: "goto_agents",
  },
  {
    name: "skills",
    command: "/skills",
    aliases: [],
    usage: "/skills",
    description: "打开技能管理",
    category: "core",
    action: "client",
    handler: "goto_skills",
  },
  {
    name: "audit",
    command: "/audit",
    aliases: [],
    usage: "/audit",
    description: "打开审计视图",
    category: "core",
    action: "client",
    handler: "goto_audit",
  },
  {
    name: "usage",
    command: "/usage",
    aliases: [],
    usage: "/usage",
    description: "打开用量报表",
    category: "core",
    action: "client",
    handler: "goto_usage",
  },
  {
    name: "memory",
    command: "/memory",
    aliases: [],
    usage: "/memory",
    description: "列出当前 Agent 的长期记忆",
    category: "system",
    action: "server",
    handler: "memory",
  },
  {
    name: "status",
    command: "/status",
    aliases: [],
    usage: "/status",
    description: "查看当前会话与最近一次运行的状态",
    category: "system",
    action: "server",
    handler: "status",
  },
];

afterEach(() => setSlashCatalog(CATALOG));

describe("客户端斜杠命令的落地计划", () => {
  it("/help 与 /new 各自对应一件事", () => {
    expect(planSlashCommand("/help")).toEqual({kind: "help"});
    expect(planSlashCommand("/new")).toEqual({kind: "new"});
  });

  it("/mode 带参数就切到那个模式", () => {
    expect(planSlashCommand("/mode plan")).toEqual({kind: "mode", mode: "plan"});
    expect(planSlashCommand("/mode craft")).toEqual({kind: "mode", mode: "craft"});
  });

  it("别名本身就是模式名：/plan 等于 /mode plan", () => {
    expect(planSlashCommand("/plan")).toEqual({kind: "mode", mode: "plan"});
    expect(planSlashCommand("/ask")).toEqual({kind: "mode", mode: "ask"});
  });

  it("模式不合法就不切，并给出用法", () => {
    const plan = planSlashCommand("/mode nonsense");
    expect(plan?.kind).toBe("invalid");
    expect(plan?.kind === "invalid" && plan.message).toContain("/mode");
    expect(planSlashCommand("/mode")?.kind).toBe("invalid");
  });

  it("切视图的命令各自去对应的页面", () => {
    expect(planSlashCommand("/agent")).toEqual({kind: "navigate", path: "/agents"});
    expect(planSlashCommand("/skills")).toEqual({kind: "navigate", path: "/skills"});
    expect(planSlashCommand("/audit")).toEqual({kind: "navigate", path: "/runs"});
    expect(planSlashCommand("/usage")).toEqual({kind: "navigate", path: "/usage"});
  });

  it("服务端命令不在浏览器里就地做", () => {
    expect(planSlashCommand("/status")).toBeUndefined();
    expect(planSlashCommand("/memory")).toBeUndefined();
  });

  it("不是命令就当普通消息", () => {
    expect(planSlashCommand("hello")).toBeUndefined();
    expect(planSlashCommand("/hepl")).toBeUndefined();
  });
});
