import {expect, it, vi} from "vitest";
import type {Run} from "../../../types";
import {buildEvalSuite, redactEvalText, sourcePrompt} from "./evalSuite";

const api = vi.hoisted(() => ({runEvents: vi.fn(), messages: vi.fn()}));
vi.mock("../../../api", () => ({api}));
const run = {id: "r", conversation_id: "c", status: "failed"} as Run;
const start = {type: "run.started", run_id: "r", payload: {conversation_id: "c", user_message_id: "m"}};
const fields = {
  name: "test",
  prompt: "contact a@example.org",
  include: "ok\nok",
  exclude: "bad",
  calls: "0",
  duration: "500",
};

it("exports only supported assertions and no permissions", () => {
  expect(buildEvalSuite(fields)).toEqual({
    name: "regression",
    cases: [
      {
        name: "test",
        prompt: "contact [EMAIL]",
        allow_tools: [],
        expect: {
          run_status: "succeeded",
          contains: ["ok"],
          not_contains: ["bad"],
          max_tool_calls: 0,
          max_duration_ms: 500,
        },
      },
    ],
  });
  for (const changes of [
    {exclude: "ok"},
    {duration: "0"},
    {calls: "-1"},
    {prompt: " "},
    {name: "x".repeat(81)},
  ]) {
    expect(buildEvalSuite({...fields, ...changes})).toBeNull();
  }
});

it("masks common secrets and contact details", () => {
  const text = redactEvalText('Bearer abcdef password="sensitive data" 13812345678 sk-1234567890');
  expect(text).not.toMatch(/abcdef|sensitive|13812345678|1234567890/);
});

it("does not read messages for unlinked or foreign starts", async () => {
  api.messages.mockReset();
  for (const event of [
    {...start, payload: {conversation_id: "c"}},
    {...start, run_id: "other"},
  ]) {
    api.runEvents.mockResolvedValue({items: [event]});
    expect(await sourcePrompt(run, {conversationId: "c", logLookup: "r", prompt: "secret"}, () => true)).toBe(
      "",
    );
  }
  expect(api.messages).not.toHaveBeenCalled();
});

it("uses only an exact user message across pages, or a matching in-memory interruption", async () => {
  api.runEvents.mockResolvedValue({items: [start]});
  const user = {id: "m", role: "user", conversation_id: "c", content: "password=secret"};
  api.messages
    .mockResolvedValueOnce({items: [{...user, role: "assistant", content: "wrong"}], total: 2})
    .mockResolvedValueOnce({items: [user], total: 2});
  const local = {conversationId: "c", logLookup: "other", prompt: "hello"};
  expect(await sourcePrompt(run, local, () => true)).toBe("password=[REDACTED]");
  expect(await sourcePrompt(run, {...local, logLookup: "r"}, () => true)).toBe("hello");
  expect(api.messages).toHaveBeenCalledTimes(2);
});
