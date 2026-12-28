import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {ConversationActivity} from "./ConversationActivity";
import {ResumeWork} from "./ResumeWork";
import {useChat} from "../../../stores/chat";

const mock = vi.hoisted(() => ({
  listSlashCommands: vi.fn(async () => ({commands: [{name: "compact", command: "/compact", aliases: []}]})),
  executeSlashCommand: vi.fn(),
  runs: vi.fn(),
  toolInvocations: vi.fn(),
  request: vi.fn(),
}));
vi.mock("../../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../api")>()),
  api: mock,
  request: mock.request,
}));

let root: Root;
beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  root = createRoot(document.body.appendChild(document.createElement("div")));
  useChat.setState({
    conversation: {id: "c", agent_id: "a", title: "chat", mode: "craft", created_at: "", updated_at: ""},
  });
});
afterEach(() => {
  act(() => root.unmount());
  useChat.getState().reset();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  document.body.replaceChildren();
});
it("distinguishes tool execution from verification and displays server context", async () => {
  useChat.setState({
    input: "draft",
    messages: [{id: "m", role: "assistant", conversation_id: "c", content: "response", created_at: ""}],
  });
  mock.executeSlashCommand.mockResolvedValue({
    data: {
      conversation_id: "c",
      message_count: 10,
      summary_message_count: 4,
      run: {run_id: "r", status: "succeeded", prompt_tokens: 124},
    },
  });
  mock.request.mockImplementation(async (path: string) =>
    path.endsWith("delivery-facts")
      ? {artifacts: [{id: "f", path: "report.pdf"}], images_attached: 0, images_skipped: 1}
      : {
          items: [
            {tool: "compare", status: "succeeded", matched: false},
            {tool: "trace", status: "succeeded"},
          ],
        },
  );
  await act(async () =>
    root.render(
      <PreferencesProvider>
        <ConversationActivity id="c" tools={[]} disabled={false} />
      </PreferencesProvider>,
    ),
  );
  expect(mock.executeSlashCommand).not.toHaveBeenCalled();
  await act(async () => document.querySelector<HTMLButtonElement>('[aria-label="会话概览"]')!.click());
  expect(mock.executeSlashCommand).toHaveBeenCalledWith("status", "c");
  const body = document.body.textContent;
  expect(body).toContain("4 / 10");
  expect(body).toContain("report.pdf");
  expect(body).toContain("通过 0 · 未通过 1 · 未判定 1");
  expect(body).toContain("暂无核验记录");
  const click = (text: string) =>
    Array.from(document.querySelectorAll("button"))
      .find((b) => b.textContent === text)!
      .click();
  await act(async () => click("压缩上下文"));
  expect(mock.executeSlashCommand).toHaveBeenCalledTimes(1);
  await act(async () => click("确认压缩"));
  expect(mock.executeSlashCommand).toHaveBeenCalledWith("compact", "c", "");
  expect(useChat.getState().input).toBe("draft");
});
it("requires review when checkpoints change and resumes with tool states only", async () => {
  const send = vi.fn(async () => true);
  mock.runs.mockResolvedValue({items: [{id: "r", status: "failed", tool_calls: 1}]});
  mock.toolInvocations.mockResolvedValue({
    total: 1,
    items: [{id: "step", tool_name: "write", status: "succeeded", arguments: {secret: "hidden"}}],
  });
  let conflict = false;
  mock.request.mockImplementation(async (path: string) =>
    path.endsWith("preview-checks") ? {items: []} : {files: [{path: "a", conflict, rewound: false}]},
  );
  await act(async () =>
    root.render(
      <PreferencesProvider>
        <ResumeWork id="c" disabled={false} send={send} />
      </PreferencesProvider>,
    ),
  );
  const resume = () =>
    Array.from(document.querySelectorAll("button"))
      .find((b) => b.textContent?.includes("从检查点继续"))!
      .click();
  conflict = true;
  await act(async () => resume());
  expect(send).not.toHaveBeenCalled();
  expect(document.body.textContent).toContain("检查点已变化");
  await act(async () => resume());
  expect(send).toHaveBeenCalledWith(expect.stringContaining("succeeded"));
  expect(send).not.toHaveBeenCalledWith(expect.stringContaining("hidden"));
});

it("hides continuation when a failed run has no file checkpoints", async () => {
  mock.runs.mockResolvedValue({items: [{id: "empty", status: "failed", tool_calls: 0}]});
  mock.request.mockImplementation(async (path: string) =>
    path.endsWith("preview-checks") ? {items: []} : {files: []},
  );
  await act(async () =>
    root.render(
      <PreferencesProvider>
        <ResumeWork id="c" disabled={false} send={vi.fn()} />
      </PreferencesProvider>,
    ),
  );
  expect(document.body.textContent).not.toContain("从检查点继续");
  expect(document.body.textContent).not.toContain("运行检查点");
});
