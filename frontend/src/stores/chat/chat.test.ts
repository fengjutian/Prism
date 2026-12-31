import {beforeEach, describe, expect, it, vi} from "vitest";

const mocks = vi.hoisted(() => ({
  conversations: vi.fn(),
  conversation: vi.fn(),
  messages: vi.fn(),
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  updateConversation: vi.fn(),
  forkConversation: vi.fn(),
  sendMessageStream: vi.fn(),
  resumeRunStream: vi.fn(),
  runs: vi.fn(),
  request: vi.fn(),
  cancelChatRun: vi.fn(),
  sendMessageOverWs: vi.fn(),
  version: vi.fn(),
  token: "",
}));

vi.mock("../../api", () => ({
  request: mocks.request,
  api: {
    cancelChatRun: mocks.cancelChatRun,
    conversations: mocks.conversations,
    conversation: mocks.conversation,
    messages: mocks.messages,
    createConversation: mocks.createConversation,
    deleteConversation: mocks.deleteConversation,
    updateConversation: mocks.updateConversation,
    forkConversation: mocks.forkConversation,
    version: mocks.version,
    runs: mocks.runs,
  },
  sendMessageStream: mocks.sendMessageStream,
  resumeRunStream: mocks.resumeRunStream,
  // cookie 会话模式下前端不存 token；这里给一个假的 tokenStore，
  // 让「有 token → 可能走 WS」这条分支可以被测到。
  tokenStore: {
    get: () => mocks.token,
    set: () => {},
  },
  ApiError: class ApiError extends Error {
    readonly status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
}));

vi.mock("../../features/chat/transport/wsTransport", () => ({
  sendMessageOverWs: mocks.sendMessageOverWs,
}));

import type {Conversation, Message} from "../../types";
import {ApiError, type StreamHandlers} from "../../api";
import {useUi} from "../ui";
import {
  reconnectBackground,
  recoverCompletedRun,
  resetWsTransportCache,
  resumeCheckpoint,
  useChat,
} from "./index";
import {enqueue, deskFor, patchDesk} from "../../features/chat/tasks/taskState";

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
  it("creates one branch on repeated clicks and keeps it if loading messages fails", async () => {
    const branch = {...conversation, id: "new-branch"};
    useChat.setState({conversation, conversations: [conversation]});
    mocks.forkConversation.mockClear().mockResolvedValueOnce({conversation: branch, messages: 2});
    mocks.conversations.mockClear();
    mocks.messages.mockRejectedValueOnce(new ApiError("temporary error", 503));
    await Promise.all([useChat.getState().fork(), useChat.getState().fork()]);
    expect(mocks.forkConversation).toHaveBeenCalledTimes(1);
    expect(mocks.conversations).not.toHaveBeenCalled();
    expect(useChat.getState().conversations).toEqual([branch, conversation]);
    expect(useChat.getState().forking).toBe(false);
    expect(useUi.getState().error).toContain("分支已创建");
    useUi.getState().clearError();
  });

  it("counts down without automatically resubmitting a limited fork", async () => {
    vi.useFakeTimers();
    try {
      useChat.setState({conversation});
      const error = Object.assign(new ApiError("limited", 429), {retryAfter: 18});
      mocks.forkConversation.mockClear().mockRejectedValueOnce(error);
      await useChat.getState().fork();
      expect(useUi.getState().error).toContain("创建会话分支");
      vi.advanceTimersByTime(5000);
      expect(useUi.getState().error).toContain("13 秒");
      await useChat.getState().fork();
      vi.advanceTimersByTime(13000);
      expect(useUi.getState().error).toBe("");
      expect(mocks.forkConversation).toHaveBeenCalledTimes(1);
    } finally {
      useUi.getState().clearError();
      vi.useRealTimers();
    }
  });
  beforeEach(() => {
    useChat.getState().reset();
    // WS 通道的部署属性缓存：每个用例都要重来，否则「开」与「关」互相污染。
    resetWsTransportCache();
    mocks.token = "";
    mocks.version.mockResolvedValue({ws_enabled: false});
    mocks.sendMessageOverWs.mockResolvedValue(undefined);
    mocks.conversation.mockResolvedValue(conversation);
  });

  it.each(["stop", "reconnect"])("releases an unavailable background run on %s", async (action) => {
    vi.useFakeTimers();
    try {
      useChat.setState({conversation, messages: [userMessage, assistantMessage]});
      const run = {id: "stale", conversation_id: conversation.id, key_id: "owner", status: "running"};
      mocks.runs.mockResolvedValue({items: [run]});
      const missing = new ApiError("unavailable", 404);
      mocks.request.mockRejectedValue(missing);
      const reconnect = reconnectBackground(conversation, "owner");
      await vi.advanceTimersByTimeAsync(0);
      expect(useChat.getState().busy).toBe(true);
      if (action === "stop") {
        mocks.cancelChatRun.mockRejectedValueOnce(missing);
        await useChat.getState().stop();
        expect(useChat.getState().busy).toBe(false);
      }
      await vi.advanceTimersByTimeAsync(4000);
      await reconnect;
      expect(useChat.getState()).toMatchObject({
        busy: false,
        stopping: false,
        activeRun: null,
        runningAgentIds: [],
        messages: [userMessage, assistantMessage],
        interruptedReply: {logLookup: "stale"},
      });
    } finally {
      mocks.runs.mockReset();
      mocks.request.mockReset();
      vi.useRealTimers();
    }
  });

  it("keeps checkpoints idle across visits until manual recovery", async () => {
    useChat.setState({conversation});
    const run = {id: "saved", conversation_id: conversation.id, key_id: "owner", status: "running"};
    mocks.runs.mockResolvedValue({items: [run]});
    mocks.request.mockClear().mockResolvedValue({state: "recoverable"});
    try {
      await reconnectBackground(conversation, "owner");
      await reconnectBackground(conversation, "owner");
      expect(useChat.getState()).toMatchObject({
        busy: false,
        activeRun: null,
        runStartedAt: null,
        runningAgentIds: [],
        recoverableRunId: "saved",
      });
      expect(mocks.request.mock.calls.every(([path]) => path.endsWith("/pause"))).toBe(true);
      mocks.request.mockResolvedValueOnce({state: "succeeded"});
      mocks.messages.mockResolvedValueOnce({items: [userMessage, assistantMessage]});
      const resumed = resumeCheckpoint(conversation, "saved");
      expect(useChat.getState().busy).toBe(true);
      await resumeCheckpoint(conversation, "saved");
      await resumed;
      expect(mocks.request.mock.calls.filter(([path]) => path.endsWith("/recover"))).toEqual([
        [`/conversations/${conversation.id}/runs/saved/recover`, {method: "POST"}],
      ]);
      expect(useChat.getState()).toMatchObject({busy: false, recoverableRunId: null});
    } finally {
      mocks.runs.mockReset();
      mocks.request.mockReset();
    }
  });

  it("rediscovers a resumable model interruption after refresh", async () => {
    useChat.setState({conversation});
    const failed = {
      id: "timed-out",
      iterations: 13,
      error_code: "model_timeout",
      conversation_id: conversation.id,
      key_id: "owner",
      status: "failed",
    };
    mocks.runs.mockResolvedValueOnce({items: []}).mockResolvedValueOnce({items: [failed]});
    mocks.request.mockResolvedValue({state: "recoverable"});
    try {
      await reconnectBackground(conversation, "owner");
      expect(useChat.getState()).toMatchObject({
        busy: false,
        recoverableRunId: "timed-out",
        interruptedReply: {
          runId: "timed-out",
          timeoutRunId: "timed-out",
          progress: {turn: 13},
          logLookup: "timed-out",
        },
      });
      expect(mocks.request.mock.calls).toEqual([[`/conversations/${conversation.id}/runs/timed-out/pause`]]);
    } finally {
      mocks.runs.mockReset();
      mocks.request.mockReset();
    }
  });

  it("reattaches after refresh without sending a second prompt", async () => {
    useChat.setState({conversation});
    const run = {id: "r1", conversation_id: conversation.id, key_id: "owner", status: "running"};
    mocks.runs
      .mockResolvedValueOnce({items: [run]})
      .mockResolvedValueOnce({items: [{...run, status: "succeeded"}]});
    mocks.resumeRunStream.mockImplementationOnce(async (_id, h: StreamHandlers) => {
      h.onCompleted?.({run_id: "r1", user_message: userMessage, assistant_message: assistantMessage});
    });
    await reconnectBackground(conversation, "owner");
    expect(useChat.getState().messages).toEqual([userMessage, assistantMessage]);
    expect(useChat.getState().busy).toBe(false);
    expect(mocks.sendMessageStream).not.toHaveBeenCalled();
  });

  it("runs queued tasks serially and attaches the acceptance checklist only to the intended message", async () => {
    useChat.setState({conversation, input: "start"});
    patchDesk("c1", {criteriaDraft: "verify totals\nverify format"});
    const seen: string[] = [];
    mocks.sendMessageStream.mockImplementation(async (_id, text, h: StreamHandlers) => {
      seen.push(text);
      if (seen.length === 1) {
        enqueue("c1", "next", true);
        enqueue("c1", "last", true);
        useChat.getState().setInput("draft");
      }
      h.onCompleted?.({
        run_id: "r",
        user_message: {...userMessage, id: "u" + seen.length},
        assistant_message: {...assistantMessage, id: "a" + seen.length},
      });
    });
    await useChat.getState().send();
    await vi.waitFor(() => expect(seen).toHaveLength(3));
    expect(seen[0]).toContain("verify totals");
    expect(seen.slice(1)).toEqual(["next", "last"]);
    expect(useChat.getState().input).toBe("draft");
    expect(deskFor("c1").queue).toEqual([]);
    expect(deskFor("c1").criteria).toHaveLength(2);
  });

  it.each(["approval", "error", "switch"])("pauses queued work on %s", async (reason) => {
    useChat.setState({conversation, input: "start"});
    mocks.sendMessageStream.mockImplementationOnce(async (_id, _text, h: StreamHandlers) => {
      enqueue("c1", "queued", true);
      if (reason === "approval") h.onApprovalRequired?.("a", "ask_user_question");
      else if (reason === "error") h.onError?.("model_timeout", "timeout");
      else {
        useChat.setState({conversation: {...conversation, id: "other"}});
        h.onCompleted?.({run_id: "r", user_message: userMessage, assistant_message: assistantMessage});
      }
    });
    await useChat.getState().send();
    expect(deskFor("c1").paused).toBe(true);
    expect(deskFor("c1").queue[0].text).toBe("queued");
    expect(deskFor("other").queue).toHaveLength(0);
  });

  it("restores a confirmed final response without replaying queued writes on a stale connection", async () => {
    useChat.setState({conversation, input: "task"});
    let release = () => {};
    mocks.sendMessageStream.mockImplementationOnce(
      (_id, _text, h: StreamHandlers) =>
        new Promise<void>((resolve) => {
          h.onStarted?.("r1", "m1");
          release = () => {
            h.onDelta?.("stale");
            resolve();
          };
        }),
    );
    const original = useChat.getState().send();
    await vi.waitFor(() => expect(useChat.getState().activeRun?.id).toBe("r1"));
    enqueue("c1", "later", true);
    mocks.resumeRunStream.mockImplementationOnce(async (_id, h: StreamHandlers) => {
      h.onCompleted?.({run_id: "r1", user_message: userMessage, assistant_message: assistantMessage});
    });
    expect(await recoverCompletedRun("r1")).toBe(true);
    release();
    await original;
    expect(useChat.getState().busy).toBe(false);
    expect(useChat.getState().messages).toEqual([userMessage, assistantMessage]);
    expect(deskFor("c1").paused).toBe(true);
    expect(mocks.sendMessageStream).toHaveBeenCalledTimes(1);
  });

  it("replays an incomplete stream without repeating the original request", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.sendMessageStream.mockImplementationOnce(async (_id, _text, h: StreamHandlers) =>
      h.onStarted?.("r1", "m1"),
    );
    mocks.resumeRunStream
      .mockRejectedValueOnce(new TypeError("offline"))
      .mockImplementationOnce(async (_id, h: StreamHandlers) => {
        h.onCompleted?.({run_id: "r1", user_message: userMessage, assistant_message: assistantMessage});
      });
    expect(await useChat.getState().send()).toBe(true);
    expect(mocks.resumeRunStream).toHaveBeenCalledTimes(2);
    expect(mocks.sendMessageStream).toHaveBeenCalledTimes(1);
    expect(useChat.getState().messages).toEqual([userMessage, assistantMessage]);
  });

  it("does not treat a failed replay as a successful answer", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.sendMessageStream.mockImplementationOnce(async (_id, _text, h: StreamHandlers) => {
      h.onStarted?.("r1", "m1");
      h.onDelta?.("partial");
      throw new TypeError("disconnected");
    });
    mocks.resumeRunStream.mockImplementationOnce(async (_id, h: StreamHandlers) => h.onEnd?.("failed"));
    expect(await useChat.getState().send()).toBe(false);
    expect(useChat.getState().interruptedReply).toMatchObject({partial: "partial", retry: undefined});
    expect(mocks.resumeRunStream).toHaveBeenCalledTimes(1);
  });

  it("loads conversations for an agent and opens the focused one", async () => {
    mocks.conversations.mockResolvedValue({items: [conversation], total: 1, limit: 50, offset: 0});
    mocks.messages.mockResolvedValue({items: [userMessage], total: 1, limit: 50, offset: 0});

    await useChat.getState().load("a1");
    await useChat.getState().open(conversation);

    expect(useChat.getState().loadedAgentId).toBe("a1");
    expect(useChat.getState().conversations).toHaveLength(1);
    expect(useChat.getState().conversation?.id).toBe("c1");
    expect(useChat.getState().messages).toHaveLength(1);
  });

  it("loads every page when restoring a long conversation", async () => {
    const firstPage = Array.from({length: 200}, (_, index) => ({
      ...userMessage,
      id: `m${index + 1}`,
    }));
    const secondPage = [
      {...assistantMessage, id: "m201"},
      {...userMessage, id: "m202"},
    ];
    mocks.messages.mockImplementation(async (_id: string, offset: number) => ({
      items: offset === 0 ? firstPage : secondPage,
      total: 202,
      limit: 200,
      offset,
    }));

    await useChat.getState().open(conversation);

    expect(mocks.messages).toHaveBeenNthCalledWith(1, conversation.id, 0, 200);
    expect(mocks.messages).toHaveBeenNthCalledWith(2, conversation.id, 200, 200);
    expect(useChat.getState().messages).toHaveLength(202);
    expect(useChat.getState().messages.at(-1)?.id).toBe("m202");
  });

  it("restores the last conversation and unsent draft when returning to an agent", async () => {
    const other = {...conversation, id: "c2", agent_id: "a2"};
    mocks.conversations.mockImplementation(async (agentId: string) => ({
      items: agentId === "a1" ? [conversation] : [other],
    }));
    mocks.messages.mockResolvedValue({items: []});
    await useChat.getState().load("a1");
    await useChat.getState().open(conversation);
    useChat.getState().setInput("draft A");
    await useChat.getState().load("a2");
    expect(useChat.getState().input).toBe("");
    await useChat.getState().open(other);
    useChat.getState().setInput("draft B");

    await useChat.getState().load("a1");
    expect(useChat.getState()).toMatchObject({conversation, input: "draft A"});
    await useChat.getState().load("a2");
    expect(useChat.getState()).toMatchObject({conversation: other, input: "draft B"});
  });

  it("isolates drafts between conversations of the same agent and rejects foreign messages", async () => {
    const other = {...conversation, id: "c2"};
    mocks.messages.mockResolvedValue({items: [userMessage]});
    await useChat.getState().open(conversation);
    useChat.getState().setInput("draft A");
    await useChat.getState().open(other);
    expect(useChat.getState()).toMatchObject({input: "", messages: []});
    useChat.getState().setInput("draft B");
    await useChat.getState().open(conversation);
    expect(useChat.getState()).toMatchObject({input: "draft A", messages: [userMessage]});
    await useChat.getState().open(other);
    expect(useChat.getState().input).toBe("draft B");
  });

  it("keeps the question and previous turns when approval ends the stream", async () => {
    useChat.setState({conversation, input: "continue", messages: [userMessage, assistantMessage]});
    mocks.sendMessageStream.mockImplementation(async (_id, _text, handlers: StreamHandlers) => {
      handlers.onStarted?.("run-1", "m3");
      handlers.onApprovalRequired?.("ap1", "ask_user");
      handlers.onApprovalRequired?.("ap1", "ask_user");
    });
    await useChat.getState().send();
    expect(useChat.getState().messages).toMatchObject([
      userMessage,
      assistantMessage,
      {id: "m3", content: "continue", role: "user", conversation_id: conversation.id},
    ]);
  });

  it("ignores approval messages from a background conversation", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.sendMessageStream.mockImplementation(async (_id, _text, handlers: StreamHandlers) => {
      handlers.onStarted?.("run-1", "m1");
      useChat.setState({conversation: {...conversation, id: "other"}, messages: []});
      handlers.onApprovalRequired?.("ap1", "ask_user");
    });
    await useChat.getState().send();
    expect(useChat.getState().messages).toEqual([]);
  });

  it("keeps streamed reasoning and progress separate from the partial answer after stopping", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.sendMessageStream.mockImplementation(async (_id, _text, handlers: StreamHandlers) => {
      handlers.onModelTurn?.(2);
      handlers.onReasoningDelta?.("检查项目");
      handlers.onReasoningDelta?.("文件");
      handlers.onToolCall?.("list_files");
      handlers.onDelta?.("已找到");
      handlers.onError?.("run_cancelled", "stopped");
    });
    await useChat.getState().send();
    expect(useChat.getState()).toMatchObject({
      streamReasoning: "",
      interruptedReply: {
        reasoning: "检查项目文件",
        partial: "已找到",
        progress: {turn: 2, tool: "list_files"},
      },
    });
  });

  it("streams a reply and appends the persisted messages", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.sendMessageStream.mockImplementation(
      async (
        _id: string,
        _text: string,
        handlers: {
          onStarted: (runId: string) => void;
          onDelta: (chunk: string) => void;
          onCompleted: (payload: {user_message: Message; assistant_message: Message}) => void;
        },
      ) => {
        handlers.onStarted("run-1");
        handlers.onDelta("hello");
        handlers.onDelta("!");
        handlers.onCompleted({user_message: userMessage, assistant_message: assistantMessage});
      },
    );

    const ok = await useChat.getState().send();

    expect(ok).toBe(true);
    expect(useChat.getState().messages.map((message) => message.id)).toEqual(["m1", "m2"]);
    expect(useChat.getState().input).toBe("");
    expect(useChat.getState().busy).toBe(false);
    expect(useChat.getState().streamText).toBe("");
    expect(useChat.getState().pendingText).toBe("");
  });

  it("keeps streaming reasoning separate and clears it when the run ends", async () => {
    useChat.setState({conversation, input: "hi"});
    let finish: (() => void) | undefined;
    mocks.sendMessageStream.mockImplementation(
      async (_id: string, _text: string, handlers: StreamHandlers) =>
        new Promise<void>((resolve) => {
          handlers.onReasoningDelta?.("先");
          handlers.onReasoningDelta?.("想一想");
          handlers.onDelta?.("答案");
          finish = () => {
            handlers.onCompleted?.({
              run_id: "run-1",
              user_message: userMessage,
              assistant_message: assistantMessage,
            });
            resolve();
          };
        }),
    );

    const pending = useChat.getState().send();
    await vi.waitFor(() => expect(finish).toBeTypeOf("function"));
    expect(useChat.getState().streamReasoning).toBe("先想一想");
    expect(useChat.getState().streamText).toBe("答案");
    finish?.();

    expect(await pending).toBe(true);
    expect(useChat.getState().streamReasoning).toBe("");
  });

  it("keeps concurrent agent runs and their messages isolated when switching conversations", async () => {
    const other = {...conversation, id: "c2", agent_id: "a2"};
    const streams = new Map<string, {handlers: StreamHandlers; finish: () => void}>();
    mocks.messages.mockResolvedValue({items: []});
    mocks.sendMessageStream.mockImplementation(
      (id: string, _text: string, handlers: StreamHandlers) =>
        new Promise<void>((finish) => {
          streams.set(id, {handlers, finish});
          handlers.onStarted?.(`run-${id}`);
        }),
    );

    await useChat.getState().open(conversation);
    useChat.getState().setInput("first");
    const first = useChat.getState().send();
    await vi.waitFor(() => expect(streams.has(conversation.id)).toBe(true));

    await useChat.getState().open(other);
    expect(useChat.getState().busy).toBe(false);
    useChat.getState().setInput("second");
    const second = useChat.getState().send();
    await vi.waitFor(() => expect(streams.has(other.id)).toBe(true));
    expect(useChat.getState().runningAgentIds).toEqual(["a1", "a2"]);

    streams.get(conversation.id)?.handlers.onDelta?.("first reply");
    streams.get(other.id)?.handlers.onDelta?.("second reply");
    expect(useChat.getState().streamText).toBe("second reply");

    await useChat.getState().open(conversation);
    expect(useChat.getState().streamText).toBe("first reply");
    expect(useChat.getState().activeRun?.id).toBe("run-c1");
    streams.get(other.id)?.handlers.onCompleted?.({
      run_id: "run-c2",
      user_message: {...userMessage, id: "m3", conversation_id: other.id},
      assistant_message: {...assistantMessage, id: "m4", conversation_id: other.id},
    });
    streams.get(other.id)?.finish();
    expect(await second).toBe(true);
    expect(useChat.getState().runningAgentIds).toEqual(["a1"]);
    expect(useChat.getState().busy).toBe(true);
    expect(useChat.getState().messages).toEqual([]);
    streams.get(conversation.id)?.handlers.onCompleted?.({
      run_id: "run-c1",
      user_message: userMessage,
      assistant_message: assistantMessage,
    });
    streams.get(conversation.id)?.finish();
    expect(await first).toBe(true);
    expect(useChat.getState().messages).toEqual([userMessage, assistantMessage]);
    expect(useChat.getState().runningAgentIds).toEqual([]);
  });

  it("refreshes the conversation title after the first completed turn", async () => {
    const untitled = {...conversation, title: "New conversation"};
    const titled = {...untitled, title: "hi"};
    useChat.setState({conversation: untitled, conversations: [untitled], input: "hi"});
    mocks.conversation.mockResolvedValue(titled);
    mocks.sendMessageStream.mockImplementation(
      async (_id: string, _text: string, handlers: {onCompleted: (payload: unknown) => void}) => {
        handlers.onCompleted({user_message: userMessage, assistant_message: assistantMessage});
      },
    );

    await useChat.getState().send();
    await vi.waitFor(() => expect(useChat.getState().conversation?.title).toBe("hi"));

    expect(useChat.getState().conversations[0].title).toBe("hi");
  });

  it("keeps acknowledged prompts across failures before the first token", async () => {
    useChat.setState({conversation, input: "original task"});
    mocks.sendMessageStream.mockImplementation(async (_id, text, handlers) => {
      handlers.onStarted?.("run-" + text, "user-" + text);
      handlers.onError?.("model_provider_error", "429");
    });
    expect(await useChat.getState().send()).toBe(false);
    useChat.setState({input: "继续"});
    expect(await useChat.getState().send()).toBe(false);
    expect(useChat.getState().messages.map((m) => [m.role, m.content])).toEqual([
      ["user", "original task"],
      ["user", "继续"],
    ]);
    expect(useChat.getState().interruptedReply?.draftId).toBe("user-继续");
  });

  it("keeps the failed prompt with the run error", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.sendMessageStream.mockImplementation(
      async (_id: string, _text: string, handlers: {onError: (code: string, message: string) => void}) => {
        handlers.onError("boom", "model failed");
      },
    );

    const ok = await useChat.getState().send();

    expect(ok).toBe(false);
    expect(useChat.getState().interruptedReply).toMatchObject({prompt: "hi", message: "model failed"});
    expect(useChat.getState().busy).toBe(false);
  });

  it("preserves partial output and prompts the user to continue after a model timeout", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.sendMessageStream.mockImplementation(async (_id, _text, handlers) => {
      handlers.onStarted?.("run_failed", "user_failed");
      handlers.onReasoningDelta?.("checking");
      handlers.onToolResult?.("visio.create", "succeeded", {artifact_id: "file", filename: "draft.vsdx"}, "");
      handlers.onDelta?.("partial");
      handlers.onError?.("model_timeout", "deadline");
    });

    expect(await useChat.getState().send()).toBe(false);
    expect(useChat.getState().interruptedReply).toMatchObject({
      prompt: "hi",
      partial: "partial",
      logLookup: "run_failed",
      timeoutRunId: "run_failed",
      retry: undefined,
    });
    expect(useChat.getState().interruptedReply?.message).toContain("deadline");
    expect(useChat.getState().interruptedReply?.message).toContain("继续任务");
    expect(useChat.getState().messages.slice(-2)).toMatchObject([
      {id: "user_failed", role: "user", content: "hi"},
      {id: "run_failed", role: "assistant", content: expect.stringContaining("partial")},
    ]);
    const failed = {id: "run_failed", conversation_id: conversation.id, key_id: "owner", status: "failed"};
    mocks.runs.mockResolvedValueOnce({items: []}).mockResolvedValueOnce({items: [failed]});
    mocks.request.mockResolvedValueOnce({state: "recoverable"});
    await reconnectBackground(conversation, "owner");
    expect(useChat.getState()).toMatchObject({
      recoverableRunId: "run_failed",
      interruptedReply: {reasoning: "checking", partial: "partial"},
      streamToolResults: [{result: {artifact_id: "file", filename: "draft.vsdx"}}],
    });
    mocks.runs.mockResolvedValueOnce({items: []}).mockResolvedValueOnce({
      items: [{...failed, id: "newer", status: "succeeded"}],
    });
    await reconnectBackground(conversation, "owner");
    expect(useChat.getState()).toMatchObject({
      interruptedReply: null,
      streamToolResults: [],
      recoverableRunId: null,
    });
    expect(mocks.sendMessageStream).toHaveBeenCalledTimes(1);
  });

  it("stops at the iteration limit and continues only after user confirmation", async () => {
    useChat.setState({conversation, input: "build it"});
    mocks.sendMessageStream
      .mockImplementationOnce(async (_id, _text, handlers) => {
        handlers.onLimitReached?.("iterations", 2000, 2000);
        handlers.onCompleted?.({
          run_id: "r1",
          user_message: userMessage,
          assistant_message: assistantMessage,
        });
      })
      .mockResolvedValueOnce(undefined);

    expect(await useChat.getState().send()).toBe(true);
    const paused = useChat.getState().interruptedReply;
    expect(paused).toMatchObject({actionLabel: "继续执行"});
    expect(paused?.message).toContain("2000");
    expect(mocks.sendMessageStream).toHaveBeenCalledTimes(1);

    paused?.retry?.();
    await vi.waitFor(() => expect(mocks.sendMessageStream).toHaveBeenCalledTimes(2));
    expect(mocks.sendMessageStream.mock.calls[1][1]).toContain("从上次停止处继续");
  });

  it("updates the conversation mode in place", async () => {
    useChat.setState({conversation, conversations: [conversation]});
    mocks.updateConversation.mockResolvedValue({...conversation, mode: "plan"});

    await useChat.getState().changeMode("plan");

    expect(useChat.getState().conversation?.mode).toBe("plan");
    expect(useChat.getState().conversations[0].mode).toBe("plan");
  });

  it("does nothing when there is no active conversation", async () => {
    const ok = await useChat.getState().send();

    expect(ok).toBe(false);
    expect(mocks.sendMessageStream).not.toHaveBeenCalled();
  });

  it("deletes the active conversation and opens the next one", async () => {
    const next = {...conversation, id: "c2", title: "next"};
    useChat.setState({conversation, conversations: [conversation, next], messages: [userMessage]});
    mocks.deleteConversation.mockResolvedValue(undefined);
    mocks.messages.mockResolvedValue({items: [], total: 0, limit: 50, offset: 0});

    await useChat.getState().remove(conversation);

    expect(mocks.deleteConversation).toHaveBeenCalledWith("c1");
    expect(useChat.getState().conversations.map((item) => item.id)).toEqual(["c2"]);
    expect(useChat.getState().conversation?.id).toBe("c2");
  });

  it("默认走 SSE：SSE 始终是主通道", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.token = "tok-1";
    mocks.version.mockResolvedValue({ws_enabled: false});
    mocks.sendMessageStream.mockResolvedValue(undefined);

    await useChat.getState().send();

    expect(mocks.sendMessageStream).toHaveBeenCalledTimes(1);
    expect(mocks.sendMessageOverWs).not.toHaveBeenCalled();
  });

  it("服务端开了 WS 且手里有 token 时改走 WS 通道", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.token = "tok-1";
    mocks.version.mockResolvedValue({ws_enabled: true});
    mocks.sendMessageOverWs.mockResolvedValue(undefined);

    await useChat.getState().send();

    expect(mocks.sendMessageOverWs).toHaveBeenCalledTimes(1);
    expect(mocks.sendMessageStream).not.toHaveBeenCalled();
  });

  it("cookie 会话模式（没有 token）时仍走 SSE——WS 握手无凭据可用", async () => {
    useChat.setState({conversation, input: "hi"});
    mocks.token = "";
    mocks.version.mockResolvedValue({ws_enabled: true});
    mocks.sendMessageStream.mockResolvedValue(undefined);

    await useChat.getState().send();

    expect(mocks.sendMessageStream).toHaveBeenCalledTimes(1);
    expect(mocks.sendMessageOverWs).not.toHaveBeenCalled();
  });

  it("带任务提示进入 Agent 时，提示会落到输入框而不是被草稿清掉", async () => {
    mocks.conversations.mockResolvedValue({items: [], total: 0, limit: 50, offset: 0});
    useChat.getState().setPendingPrompt("请帮我写一份调研报告");

    await useChat.getState().load("a1");

    expect(useChat.getState().input).toBe("请帮我写一份调研报告");
    expect(useChat.getState().pendingPrompt).toBe("");
  });
});
