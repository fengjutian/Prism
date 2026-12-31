import {afterEach, expect, it, vi} from "vitest";
import {buildEvalSuite} from "./evalSuite";
import {
  compareReports,
  evaluateCase,
  gate,
  parseSuite,
  readLibrary,
  saveVersion,
  type Report,
} from "./evalLibrary";

const mocks = vi.hoisted(() => ({
  api: {createConversation: vi.fn(), sendMessage: vi.fn()},
  request: vi.fn(),
}));
vi.mock("../../../api", () => mocks);
const item = {
  name: "sum",
  prompt: "2+2",
  expect: {contains: ["4"], not_contains: ["wrong"], max_tool_calls: 0},
};
const suite = {name: "math", cases: [item]};
const result = {name: "sum", ms: 8, failures: []};
const report: Report = {
  id: "a",
  version: "v",
  suite: "math",
  created: "now",
  agent: "a",
  total: 2,
  threshold: 50,
  results: [result, {name: "second", ms: 2, failures: ["contains"]}],
};
afterEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});
it("accepts confirmed drafts and rejects unsupported suites without dropping assertions", () => {
  const draft = buildEvalSuite({
    name: "draft",
    prompt: "hello",
    include: "ok",
    exclude: "",
    duration: "",
    calls: "0",
  });
  expect(parseSuite(JSON.stringify(draft))).toEqual(draft);
  for (const bad of [
    {mock_reply: "4"},
    {allow_tools: ["write"]},
    {expect: {regex: "a"}},
    {expect: {}},
    {expect: {max_tool_calls: -1}},
  ]) {
    expect(parseSuite(JSON.stringify({...suite, cases: [{...item, ...bad}]}))).toBeNull();
  }
  expect(parseSuite(JSON.stringify({...suite, cases: [item, item]}))).toBeNull();
});
it("preserves previous versions and separates accounts", () => {
  saveVersion("user", JSON.stringify(suite));
  const data = saveVersion("user", JSON.stringify({...suite, name: "other"}));
  expect(data.versions[0].id).not.toBe(data.versions[1].id);
  expect(readLibrary("user").versions[1].suite).toEqual(suite);
  expect(readLibrary("guest").versions).toEqual([]);
  expect(() => readLibrary("")).toThrow();
});
it("uses the unrounded threshold and blocks incomplete batches and execution errors", () => {
  expect(gate(report).ok).toBe(true);
  expect(gate({...report, threshold: 51}).ok).toBe(false);
  expect(gate({...report, results: [result]}).ok).toBe(false);
  expect(gate({...report, results: [result, {...result, name: "second", failures: ["execution"]}]}).ok).toBe(
    false,
  );
});
it("compares by name across additions, removals and changed outcomes", () => {
  const changes = compareReports(
    {...report, results: [...report.results, {...result, name: "old"}]},
    {
      ...report,
      results: [
        {...result, name: "second"},
        {...result, failures: ["contains"], ms: 10},
        {...result, name: "new"},
      ],
    },
  );
  expect(changes.map((c) => c.change)).toEqual(["worse", "better", "removed", "added"]);
  expect(changes[0].delta).toBe(2);
});
it("requires the selected agent and ask mode before sending", async () => {
  mocks.api.createConversation.mockResolvedValue({id: "c", agent_id: "a", mode: "craft"});
  expect((await evaluateCase("a", item, () => true)).failures).toEqual(["execution"]);
  expect(mocks.api.sendMessage).not.toHaveBeenCalled();
});
it("reports assertion codes without persisting the model answer", async () => {
  mocks.api.createConversation.mockResolvedValue({id: "c", agent_id: "a", mode: "ask"});
  mocks.api.sendMessage.mockResolvedValue({run_id: "r", assistant_message: {content: "wrong private"}});
  mocks.request.mockResolvedValue({
    id: "r",
    agent_id: "a",
    conversation_id: "c",
    status: "succeeded",
    tool_calls: 1,
  });
  const outcome = await evaluateCase("a", item, () => true);
  expect(mocks.api.createConversation).toHaveBeenCalledWith("a", "ask");
  expect(outcome.failures).toEqual(["contains", "not_contains", "max_tool_calls"]);
  expect(JSON.stringify(outcome)).not.toContain("private");
});
