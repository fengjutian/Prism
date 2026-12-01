import { describe, expect, it } from "vitest";
import { matchSlashCommand, suggestSlashCommands } from "./slashCommands";

describe("slash commands", () => {
  it("matches an exact command, case-insensitively", () => {
    expect(matchSlashCommand("/help")?.name).toBe("/help");
    expect(matchSlashCommand("  /NEW ")?.name).toBe("/new");
  });

  it("does not match commands with trailing arguments", () => {
    expect(matchSlashCommand("/help me")).toBeUndefined();
  });

  it("does not match plain text", () => {
    expect(matchSlashCommand("hello")).toBeUndefined();
  });

  it("suggests everything on a bare slash", () => {
    expect(suggestSlashCommands("/").map((command) => command.name)).toEqual(["/help", "/new"]);
  });

  it("filters suggestions by prefix", () => {
    expect(suggestSlashCommands("/h").map((command) => command.name)).toEqual(["/help"]);
  });

  it("stops suggesting once the input leaves the command name", () => {
    expect(suggestSlashCommands("/new ")).toEqual([]);
    expect(suggestSlashCommands("plain")).toEqual([]);
  });
});
