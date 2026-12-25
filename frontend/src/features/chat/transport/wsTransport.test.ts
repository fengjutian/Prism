import {describe, expect, it, vi} from "vitest";
import {dispatchWsEvent, sendMessageOverWs} from "./wsTransport";
import type {WsSocket} from "./wsClient";

/**
 * WS 传输层的两件事：
 *
 * 1. **帧 → 回调的映射**必须与 SSE 那套一一对应（事件名相同、载荷形状相同）；
 * 2. **结束信号**：`completed` / `error` 事件结束这次等待；
 *    连接异常关闭则**抛错**，交给上层用 SSE 回放把最终结果取回来。
 */

it("forwards the capability snapshot with each turn", () => {
  const onModelTurn = vi.fn();
  const capabilities = {phase: "fallback", reason: "denied", offered: 0, calls: 2, probes: 1};
  dispatchWsEvent({type: "model.turn_started", turn: 3, capabilities}, {onModelTurn});
  expect(onModelTurn).toHaveBeenCalledWith(3, capabilities);
});

class FakeSocket implements WsSocket {
  sent: string[] = [];
  closed = false;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

  send(data: string): void {
    this.sent.push(data);
  }
  close(): void {
    this.closed = true;
  }
  open(): void {
    this.onopen?.({} as Event);
  }
  emit(frame: unknown): void {
    this.onmessage?.({data: JSON.stringify(frame)} as MessageEvent);
  }
  emitRaw(text: string): void {
    this.onmessage?.({data: text} as MessageEvent);
  }
  closeWith(code = 1006, reason = ""): void {
    this.onclose?.({code, reason} as CloseEvent);
  }
}

function newHandlers() {
  return {
    onStarted: vi.fn(),
    onDelta: vi.fn(),
    onReasoningDelta: vi.fn(),
    onToolCall: vi.fn(),
    onToolResult: vi.fn(),
    onToolLog: vi.fn(),
    onLimitReached: vi.fn(),
    onCompleted: vi.fn(),
    onEnd: vi.fn(),
    onApprovalRequired: vi.fn(),
    onError: vi.fn(),
  };
}

describe("帧 → 回调的映射", () => {
  it("事件名与 SSE 一致，载荷形状也一致", () => {
    const handlers = newHandlers();

    dispatchWsEvent({type: "run.started", run_id: "r1", user_message_id: "m1", seq: 1}, handlers);
    dispatchWsEvent({type: "delta", text: "你好", seq: 2}, handlers);
    dispatchWsEvent({type: "reasoning.delta", text: "先想一想", seq: 10}, handlers);
    dispatchWsEvent({type: "tool.call", tool: "echo", seq: 3}, handlers);
    dispatchWsEvent(
      {type: "tool.result", tool: "echo", status: "ok", result: {v: 1}, renderer: "custom", seq: 4},
      handlers,
    );
    dispatchWsEvent({type: "tool.log", tool: "echo", stream: "stdout", text: "log", seq: 5}, handlers);
    dispatchWsEvent({type: "run.limit_reached", reason: "iterations", used: 2000, limit: 2000}, handlers);
    dispatchWsEvent(
      {type: "completed", run_id: "r1", user_message: {id: "u"}, assistant_message: {id: "a"}, seq: 6},
      handlers,
    );
    dispatchWsEvent({type: "stream.end", status: "succeeded", seq: 7}, handlers);
    dispatchWsEvent({type: "run.waiting_approval", approval_id: "ap1", tool: "echo", seq: 8}, handlers);
    dispatchWsEvent({type: "error", code: "validation_error", message: "坏了", seq: 9}, handlers);

    expect(handlers.onStarted).toHaveBeenCalledWith("r1", "m1");
    expect(handlers.onDelta).toHaveBeenCalledWith("你好");
    expect(handlers.onReasoningDelta).toHaveBeenCalledWith("先想一想");
    expect(handlers.onToolCall).toHaveBeenCalledWith("echo");
    expect(handlers.onToolResult).toHaveBeenCalledWith("echo", "ok", {v: 1}, "custom", undefined);
    expect(handlers.onToolLog).toHaveBeenCalledWith("echo", "stdout", "log");
    expect(handlers.onLimitReached).toHaveBeenCalledWith("iterations", 2000, 2000);
    expect(handlers.onCompleted).toHaveBeenCalledWith({
      run_id: "r1",
      user_message: {id: "u"},
      assistant_message: {id: "a"},
    });
    expect(handlers.onEnd).toHaveBeenCalledWith("succeeded", undefined);
    expect(handlers.onApprovalRequired).toHaveBeenCalledWith("ap1", "echo");
    expect(handlers.onError).toHaveBeenCalledWith("validation_error", "坏了", false);
  });

  it("forwards a safe tool failure reason", () => {
    const handlers = newHandlers();

    dispatchWsEvent(
      {
        type: "tool.result",
        tool: "spawn_subagent",
        status: "failed",
        error_code: "model_provider_error",
        error_message: "专家模型暂时不可用",
        seq: 1,
      },
      handlers,
    );

    expect(handlers.onToolResult).toHaveBeenCalledWith("spawn_subagent", "failed", undefined, undefined, {
      code: "model_provider_error",
      message: "专家模型暂时不可用",
    });
  });

  it("认不出的事件静默忽略，不打断这一帧", () => {
    const handlers = newHandlers();
    expect(() => dispatchWsEvent({type: "未来事件", x: 1}, handlers)).not.toThrow();
    expect(handlers.onDelta).not.toHaveBeenCalled();
  });
});

describe("一次完整的 WS 对话", () => {
  it("握手后发出消息帧，收到 completed 就结束", async () => {
    const created: {socket: FakeSocket | null} = {socket: null};
    const handlers = newHandlers();
    const promise = sendMessageOverWs({
      conversationId: "c1",
      content: "你好",
      token: "t1",
      handlers,
      base: "http://127.0.0.1:18765/api/v1",
      createSocket: () => {
        created.socket = new FakeSocket();
        return created.socket;
      },
    });
    const socket = created.socket!;

    socket.open();
    expect(socket.sent).toHaveLength(1);
    expect(JSON.parse(socket.sent[0])).toEqual({type: "message", content: "你好"});

    socket.emit({type: "run.started", run_id: "r1", seq: 1});
    socket.emit({type: "delta", text: "你", seq: 2});
    socket.emit({
      type: "completed",
      run_id: "r1",
      user_message: {id: "u"},
      assistant_message: {id: "a"},
      seq: 3,
    });

    await expect(promise).resolves.toBeUndefined();
    expect(handlers.onStarted).toHaveBeenCalledWith("r1");
    expect(handlers.onDelta).toHaveBeenCalledWith("你");
    expect(handlers.onCompleted).toHaveBeenCalled();
    // 结束后连接要收掉，不能留着一条空连接。
    expect(socket.closed).toBe(true);
  });

  it("非法 JSON 的帧被忽略，后续帧照常处理", async () => {
    const created: {socket: FakeSocket | null} = {socket: null};
    const handlers = newHandlers();
    const promise = sendMessageOverWs({
      conversationId: "c1",
      content: "你好",
      token: "t1",
      handlers,
      base: "http://127.0.0.1:18765/api/v1",
      createSocket: () => {
        created.socket = new FakeSocket();
        return created.socket;
      },
    });
    const socket = created.socket!;
    socket.open();

    socket.emitRaw("这不是 JSON");
    socket.emit({type: "delta", text: "还在", seq: 1});
    socket.emit({type: "completed", user_message: {id: "u"}, assistant_message: {id: "a"}, seq: 2});

    await promise;
    expect(handlers.onDelta).toHaveBeenCalledWith("还在");
  });

  it("服务端发 error 事件：通知回调后正常结束（不算传输失败）", async () => {
    const created: {socket: FakeSocket | null} = {socket: null};
    const handlers = newHandlers();
    const promise = sendMessageOverWs({
      conversationId: "c1",
      content: "你好",
      token: "t1",
      handlers,
      base: "http://127.0.0.1:18765/api/v1",
      createSocket: () => {
        created.socket = new FakeSocket();
        return created.socket;
      },
    });
    const socket = created.socket!;
    socket.open();

    socket.emit({type: "error", code: "validation_error", message: "坏了", seq: 1});

    await expect(promise).resolves.toBeUndefined();
    expect(handlers.onError).toHaveBeenCalledWith("validation_error", "坏了", false);
  });

  it("没等到 completed 就断开：抛错，交给上层回放", async () => {
    const created: {socket: FakeSocket | null} = {socket: null};
    const handlers = newHandlers();
    const promise = sendMessageOverWs({
      conversationId: "c1",
      content: "你好",
      token: "t1",
      handlers,
      base: "http://127.0.0.1:18765/api/v1",
      createSocket: () => {
        created.socket = new FakeSocket();
        return created.socket;
      },
    });
    const socket = created.socket!;
    socket.open();
    socket.emit({type: "run.started", run_id: "r1", seq: 1});

    socket.closeWith(1006, "断了");

    await expect(promise).rejects.toThrow(/WebSocket/);
  });
});

it("forwards valid model retry deadlines only", () => {
  const onRetryWait = vi.fn();
  dispatchWsEvent({type: "model.retry_wait", kind: "busy", until_ms: 1234}, {onRetryWait});
  dispatchWsEvent({type: "model.retry_wait", kind: "quota", until_ms: 1234}, {onRetryWait});
  expect(onRetryWait.mock.calls).toEqual([[{kind: "busy", until: 1234}]]);
});
