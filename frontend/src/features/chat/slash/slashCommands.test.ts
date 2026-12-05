import {afterEach, describe, expect, it} from "vitest";
import {matchSlashCommand, setSlashCatalog, slashCommandArgs, suggestSlashCommands} from "./slashCommands";
import type {SlashCommandSpec} from "../../../types";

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

afterEach(() => setSlashCatalog(FALLBACK));

describe("slash commands", () => {
  it("matches an exact command, case-insensitively", () => {
    expect(matchSlashCommand("/help")?.name).toBe("help");
    expect(matchSlashCommand("  /NEW ")?.name).toBe("new");
  });

  it("keeps the command and hands arguments to the command itself", () => {
    expect(matchSlashCommand("/help me")?.name).toBe("help");
    expect(slashCommandArgs("/help me now")).toBe("me now");
    expect(slashCommandArgs("/help")).toBe("");
  });

  it("does not match plain text", () => {
    expect(matchSlashCommand("hello")).toBeUndefined();
  });

  it("suggests everything on a bare slash", () => {
    expect(suggestSlashCommands("/").map((command) => command.name)).toEqual(["help", "new"]);
  });

  it("filters suggestions by prefix", () => {
    expect(suggestSlashCommands("/h").map((command) => command.name)).toEqual(["help"]);
  });

  it("stops suggesting once the input leaves the command name", () => {
    expect(suggestSlashCommands("/new ")).toEqual([]);
    expect(suggestSlashCommands("plain")).toEqual([]);
  });

  it("uses the server catalog when it is available, including aliases", () => {
    setSlashCatalog([
      ...FALLBACK,
      {
        name: "compact",
        command: "/compact",
        aliases: [],
        usage: "/compact",
        description: "立即压缩当前会话历史",
        category: "system",
        action: "server",
        handler: "compact",
      },
      {
        name: "mode",
        command: "/mode",
        aliases: ["ask", "plan", "craft"],
        usage: "/mode <ask|plan|craft>",
        description: "切换模式",
        category: "core",
        action: "client",
        handler: "switch_mode",
      },
    ]);
    expect(matchSlashCommand("/compact")?.action).toBe("server");
    expect(matchSlashCommand("/plan")?.name).toBe("mode");
    expect(suggestSlashCommands("/c").map((command) => command.name)).toEqual(["compact"]);
  });
});
