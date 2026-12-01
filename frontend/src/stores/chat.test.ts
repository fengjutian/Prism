import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  conversations: vi.fn(),
  messages: vi.fn(),
  createConversation: vi.fn(),
  updateConversation: vi.fn(),
  forkConversation: vi.fn(),
  sendMessageStream: vi.fn(),
  resumeRunStream: vi.fn(),
}));

vi.mock("../api", () => ({
  api: {
    conversations: mocks.conversations,
    messages: mocks.messages,
    createConversation: mocks.createConversation,
    updateConversation: mocks.updateConversation,
    forkConversation: mocks.forkConversation,
  },
  sendMessageStream: mocks.sendMessageStream,
  resumeRunStream: mocks.resumeRunStream,
  ApiError: class ApiError extends Error {
    readonly status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
}));

import type { Conversation, Message } from "../types";
import { useChat } from "./chat";

const conversation: Conversation = {
  id: "c1",
  agent_id: "a1",
  title: "hello",
  mode: "craft",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const userMessage: Message = {
  id: "m1",
  conversation_id: "c1",
  role: "user",
  content: "hi",
  created_at: "2026-12-01T00:00:00Z",
};

const assistantMessage: Message = {
  id: "m2",
  conversation_id: "c1",
  role: "assistant",
  content: "hello!",
  created_at: "2026-12-01T00:00:01Z",
};

describe("chat store", () => {
  beforeEach(() => {
    useChat.getState().reset();
  });

  it("loads conversations for an agent and opens the focused one", async () => {
    mocks.conversations.mockResolvedValue({ items: [conversation], total: 1, limit: 50, offset: 0 });
    mocks.messages.mockResolvedValue({ items: [userMessage], total: 1, limit: 50, offset: 0 });

    await useChat.getState().load("a1");
    await useChat.getState().open(conversation);

    expect(useChat.getState().loadedAgentId).toBe("a1");
    expect(useChat.getState().conversations).toHaveLength(1);
    expect(useChat.getState().conversation?.id).toBe("c1");
    expect(useChat.getState().messages).toHaveLength(1);
  });

  it("streams a reply and appends the persisted messages", async () => {
    useChat.setState({ conversation, input: "hi" });
    mocks.sendMessageStream.mockImplementation(async (
      _id: string,
      _text: string,
      handlers: {
        onStarted: (runId: string) => void;
        onDelta: (chunk: string) => void;
        onCompleted: (payload: { user_message: Message; assistant_message: Message }) => void;
      },
    ) => {
      handlers.onStarted("run-1");
      handlers.onDelta("hello");
      handlers.onDelta("!");
      handlers.onCompleted({ user_message: userMessage, assistant_message: assistantMessage });
    });

    const ok = await useChat.getState().send();

    expect(ok).toBe(true);
    expect(useChat.getState().messages.map((message) => message.id)).toEqual(["m1", "m2"]);
    expect(useChat.getState().input).toBe("");
    expect(useChat.getState().busy).toBe(false);
    expect(useChat.getState().streamText).toBe("");
    expect(useChat.getState().pendingText).toBe("");
  });

  it("restores the draft when the stream reports an error", async () => {
    useChat.setState({ conversation, input: "hi" });
    mocks.sendMessageStream.mockImplementation(async (
      _id: string,
      _text: string,
      handlers: { onError: (code: string, message: string) => void },
    ) => {
      handlers.onError("boom", "model failed");
    });

    const ok = await useChat.getState().send();

    expect(ok).toBe(false);
    expect(useChat.getState().input).toBe("hi");
    expect(useChat.getState().busy).toBe(false);
  });

  it("updates the conversation mode in place", async () => {
    useChat.setState({ conversation, conversations: [conversation] });
    mocks.updateConversation.mockResolvedValue({ ...conversation, mode: "plan" });

    await useChat.getState().changeMode("plan");

    expect(useChat.getState().conversation?.mode).toBe("plan");
    expect(useChat.getState().conversations[0].mode).toBe("plan");
  });

  it("does nothing when there is no active conversation", async () => {
    const ok = await useChat.getState().send();

    expect(ok).toBe(false);
    expect(mocks.sendMessageStream).not.toHaveBeenCalled();
  });
});
