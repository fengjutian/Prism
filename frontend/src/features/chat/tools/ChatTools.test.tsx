import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {ChatTools, RunWatch} from "./ChatTools";
import {deskFor, patchDesk} from "../tasks/taskState";
import type {Conversation, Message} from "../../../types";

const mocks = vi.hoisted(() => ({
  request: vi.fn(),
  messages: vi.fn(async () => ({items: [], total: 0})),
  send: vi.fn(async (_text: string) => true),
}));
vi.mock("../../../api", async (original) => ({
  ...(await original<typeof import("../../../api")>()),
  request: mocks.request,
  api: mocks,
}));
const conversation: Conversation = {
  id: "c",
  title: "Q1",
  agent_id: "a",
  mode: "craft",
  created_at: "",
  updated_at: "",
};
const target = {...conversation, id: "fork"};
const message: Message = {id: "q", role: "user", conversation_id: "c", content: "原始问题", created_at: ""};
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
    conversation,
    conversations: [conversation],
    messages: [message, {...message, role: "assistant", id: "answer", content: "之前回复"}],
  });
});
afterEach(() => {
  act(() => root.unmount());
  useChat.getState().reset();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  document.body.replaceChildren();
});
async function render() {
  await act(async () =>
    root.render(
      <PreferencesProvider>
        <ChatTools conversation={conversation} tools={[]} send={mocks.send} />
      </PreferencesProvider>,
    ),
  );
}
async function click(label: string) {
  await act(async () =>
    Array.from(document.querySelectorAll("button"))
      .find((b) => b.textContent === label || b.getAttribute("aria-label") === label)!
      .click(),
  );
}
async function type(label: string, text: string) {
  const field = document.querySelector(`[aria-label="${label}"]`)!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value")!.set!.call(field, text);
    field.dispatchEvent(new Event("input", {bubbles: true}));
  });
}
it("branches before a question, sends the revised prompt and keeps both versions", async () => {
  mocks.request.mockResolvedValueOnce({conversation: target});
  patchDesk("c", {edit: "q"});
  await render();
  await type("编辑并重新生成", "修改问题");
  await click("新分支重新生成");
  expect(mocks.request).toHaveBeenCalledWith(
    "/conversations/c/fork?before=true",
    expect.objectContaining({body: JSON.stringify({up_to_message_id: "q", title: "修改问题"})}),
  );
  expect(useChat.getState().conversation?.id).toBe("fork");
  expect(mocks.send).toHaveBeenCalledWith("修改问题");
  expect(deskFor("fork").versions.map((v) => v.id)).toEqual(["c", "fork"]);
});
it("leaves an attachment edit as a draft", async () => {
  mocks.request.mockResolvedValueOnce({conversation: target});
  useChat.setState({
    messages: [{...message, attachments: [{filename: "doc.txt"}] as Message["attachments"]}],
  });
  patchDesk("c", {edit: "q"});
  await render();
  await click("创建新会话草稿");
  expect(mocks.send).not.toHaveBeenCalled();
  expect(useChat.getState().input).toBe(message.content);
});
it("hands off an editable extract without automatically sending", async () => {
  mocks.request.mockResolvedValueOnce({conversation: target});
  await render();
  await click("对话工具");
  await click("交接");
  const text = document.querySelector<HTMLTextAreaElement>("textarea")!.value;
  expect(text).toContain("原始问题");
  expect(text).toContain("之前回复");
  await click("创建新会话草稿");
  expect(useChat.getState().input).toBe(text);
  expect(mocks.send).not.toHaveBeenCalled();
});
it("saves only the confirmed correction in the source agent scope", async () => {
  mocks.request.mockResolvedValueOnce({});
  patchDesk("c", {correction: "answer"});
  await render();
  await type("纠错学习", "只使用财年");
  expect(mocks.request).not.toHaveBeenCalled();
  await click("确认保存纠正");
  expect(JSON.parse(mocks.request.mock.calls[0][1].body)).toEqual({
    content: "只使用财年",
    tags: ["correction"],
    agent_id: "a",
    source_conversation_id: "c",
  });
});
it("quotes the selected lines while preserving the draft", async () => {
  useChat.setState({input: "原草稿"});
  await render();
  const list = document.body.appendChild(document.createElement("div"));
  list.dataset.chatId = "c";
  const bubble = list.appendChild(document.createElement("p"));
  bubble.className = "chat-message";
  bubble.textContent = "a\nb";
  const range = document.createRange();
  range.selectNodeContents(bubble);
  await act(async () => {
    window.getSelection()?.removeAllRanges();
    window.getSelection()!.addRange(range);
    document.dispatchEvent(new Event("selectionchange"));
  });
  await click("引用追问");
  expect(useChat.getState().input).toBe("原草稿\n> a\n> b\n\n");
});
it("checks an idle run and clears the notice on fresh output", async () => {
  vi.useFakeTimers();
  mocks.request.mockResolvedValueOnce({status: "running"});
  await act(async () =>
    root.render(
      <PreferencesProvider>
        <RunWatch runId="r" />
      </PreferencesProvider>,
    ),
  );
  await act(async () => vi.advanceTimersByTimeAsync(60000));
  expect(mocks.request).toHaveBeenCalledWith("/runs/r", expect.objectContaining({signal: expect.anything()}));
  expect(document.body.textContent).toContain("服务端仍在执行");
  expect(document.querySelector(".run-watch:not(.is-warning) svg")).toBeTruthy();
  expect(document.body.textContent).toContain("1 分 0 秒");
  act(() => useChat.setState({streamText: "new"}));
  expect(document.body.textContent).not.toContain("服务端仍在执行");
});
