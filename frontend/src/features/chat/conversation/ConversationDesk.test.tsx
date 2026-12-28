import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {request} from "../../../api";
import {useChat} from "../../../stores/chat";
import type {Message, Conversation} from "../../../types";
import {ConversationDesk, reviewInput} from "./ConversationDesk";
import {readPosition, storePosition} from "./readingPosition";

vi.mock("../../../api", async (original) => ({
  ...(await original<typeof import("../../../api")>()),
  request: vi.fn(),
}));
vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));
const rows = [
  {role: "user", content: "one", id: "first"},
  {role: "assistant", content: "two", id: "second"},
  {role: "user", content: "three", id: "last"},
] as Message[];
it("examines only the requests preceding the answer", () => {
  expect(reviewInput("reflect", rows, "draft")).not.toContain("three");
  expect(reviewInput("coverage", rows, "draft")).toContain("two");
  expect(reviewInput("conflicts", rows, "draft")).toContain("three");
  expect(reviewInput("conflicts", rows, "draft")).toContain("draft");
  expect(reviewInput("coverage", rows.slice(0, 1), "")).toBe("");
});
it("keeps reading positions private to the viewer and restores follow mode", () => {
  storePosition("u", "c", 135);
  expect(readPosition("u", "c")).toBe(135);
  expect(readPosition("other", "c")).toBeUndefined();
  storePosition("u", "c", Infinity);
  expect(readPosition("u", "c")).toBe(Infinity);
  localStorage.clear();
});
it("selects matching messages, bookmarks in bulk and excludes the same ids on the server", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const chat = {id: "c", agent_id: "agent"} as Conversation;
  const options = {temporary: false, excluded: [], turns: 2, seconds: 0, calls: 0};
  vi.mocked(request)
    .mockResolvedValueOnce(options)
    .mockResolvedValueOnce({...options, excluded: rows.map((r) => r.id)});
  useChat.setState({conversation: chat, messages: rows, busy: false});
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const click = (text: string) =>
    act(async () => {
      const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === text);
      expect(button).toBeDefined();
      button?.click();
    });
  try {
    await act(async () => root.render(<ConversationDesk chat={chat} close={vi.fn()} owner="u" />));
    await click("全选匹配");
    await click("加书签");
    expect(JSON.parse(localStorage.getItem("prism:marks:u") ?? "[]")).toHaveLength(3);
    await click("上下文");
    await click("排除所选");
    expect(request).toHaveBeenCalledWith("/conversations/c/controls", {
      method: "PUT",
      body: JSON.stringify({...options, excluded: ["first", "second", "last"]}),
    });
    expect(host.textContent).toContain("排除 3");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    localStorage.clear();
    useChat.getState().reset();
  }
});
