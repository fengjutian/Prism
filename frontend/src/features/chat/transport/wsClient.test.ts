import {beforeEach, describe, expect, it, vi} from "vitest";
import {buildWsUrl, openWsRunEvents, openWsStream} from "./wsClient";
import type {WsEvent, WsSocket} from "./wsClient";

/**
 * WebSocket 网关前端客户端的测试。
 *
 * 全部用注入的假 WebSocket，不碰真实网络：这里要钉住的是
 * 「URL 拼对」「帧形状对」「脏帧不打死连接」「close 幂等」。
 */

/** 假 WebSocket：只实现本模块用到的成员，行为照着浏览器来。 */
class FakeSocket {
  static instances: FakeSocket[] = [];

  static last(): FakeSocket {
    const socket = FakeSocket.instances.at(-1);
    if (!socket) throw new Error("没有创建 WebSocket");
    return socket;
  }

  url: string;
  sent: string[] = [];
  closeCalls = 0;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.closeCalls += 1;
    // 浏览器在 close() 之后一定会补一个 close 事件。
    this.emitClose(1000, "closed by client");
  }

  /** 模拟握手完成。 */
  open(): void {
    this.onopen?.(new Event("open"));
  }

  /** 模拟服务端推一帧。 */
  emit(data: unknown): void {
    this.onmessage?.({data} as MessageEvent);
  }

  emitClose(code: number, reason: string): void {
    this.onclose?.({code, reason} as CloseEvent);
  }

  emitError(): void {
    this.onerror?.(new Event("error"));
  }
}

const fakeFactory = (url: string): WsSocket => new FakeSocket(url);

beforeEach(() => {
  FakeSocket.instances = [];
});

describe("URL 构造", () => {
  it("相对 base：走页面 origin，http 换 ws", () => {
    const url = buildWsUrl(
      "/ws/stream",
      {token: "t1", conversation_id: "c1"},
      {
        base: "/api/v1",
        origin: "http://localhost:5173",
      },
    );
    expect(url).toBe("ws://localhost:5173/api/v1/ws/stream?token=t1&conversation_id=c1");
  });

  it("相对 base + https 页面 → wss", () => {
    const url = buildWsUrl(
      "/ws/stream",
      {token: "t1"},
      {
        base: "/api/v1",
        origin: "https://agents.example.com",
      },
    );
    expect(url).toBe("wss://agents.example.com/api/v1/ws/stream?token=t1");
  });

  it("绝对 base：只换协议，其余部分不变", () => {
    const url = buildWsUrl(
      "/ws/stream",
      {token: "t1"},
      {
        base: "http://127.0.0.1:18765/api/v1",
      },
    );
    expect(url).toBe("ws://127.0.0.1:18765/api/v1/ws/stream?token=t1");
  });

  it("绝对 base + https → wss", () => {
    const url = buildWsUrl(
      "/ws/stream",
      {token: "t1"},
      {
        base: "https://agents.example.com/api/v1",
      },
    );
    expect(url).toBe("wss://agents.example.com/api/v1/ws/stream?token=t1");
  });

  it("token 与其它 query 值都要 encodeURIComponent", () => {
    const url = buildWsUrl(
      "/ws/stream",
      {token: "a b+c/d=", conversation_id: "会话 1"},
      {
        base: "/api/v1",
        origin: "http://localhost:5173",
      },
    );
    expect(url).toContain("?token=a%20b%2Bc%2Fd%3D&conversation_id=%E4%BC%9A%E8%AF%9D%201");
  });

  it("不传 base 时用当前配置，且仍是 ws 协议", () => {
    const url = buildWsUrl("/ws/stream", {token: "t1"});
    expect(url.startsWith("ws://") || url.startsWith("wss://")).toBe(true);
    expect(url).toContain("/ws/stream?token=t1");
  });
});

describe("主通道", () => {
  it("URL 带 token 与 conversation_id", () => {
    openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: () => {},
      base: "http://127.0.0.1:18765/api/v1",
      createSocket: fakeFactory,
    });
    expect(FakeSocket.last().url).toBe("ws://127.0.0.1:18765/api/v1/ws/stream?token=t1&conversation_id=c1");
  });

  it('send 发的是 {"type":"message","content":…}', () => {
    const handle = openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: () => {},
      createSocket: fakeFactory,
    });
    FakeSocket.last().open();

    handle.send("你好");

    const sent = FakeSocket.last().sent;
    expect(sent).toHaveLength(1);
    expect(JSON.parse(sent[0])).toEqual({type: "message", content: "你好"});
  });

  it("带 mode 时帧里含 mode", () => {
    const handle = openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: () => {},
      createSocket: fakeFactory,
    });
    FakeSocket.last().open();

    handle.send("你好", "ask");

    expect(JSON.parse(FakeSocket.last().sent[0])).toEqual({
      type: "message",
      content: "你好",
      mode: "ask",
    });
  });

  it("握手完成前发的消息排队，握手后自动发出", () => {
    const handle = openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: () => {},
      createSocket: fakeFactory,
    });
    const socket = FakeSocket.last();

    handle.send("你好");
    expect(socket.sent).toHaveLength(0);

    socket.open();
    expect(socket.sent).toHaveLength(1);
    expect(JSON.parse(socket.sent[0])).toEqual({type: "message", content: "你好"});
  });

  it("非法 JSON 的帧只丢这一帧，后续合法帧照常回调", () => {
    const events: WsEvent[] = [];
    openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: (event) => events.push(event),
      createSocket: fakeFactory,
    });
    const socket = FakeSocket.last();
    socket.open();

    expect(() => socket.emit("{不是 JSON")).not.toThrow();
    expect(() => socket.emit("[1,2,3]")).not.toThrow();
    expect(events).toHaveLength(0);

    socket.emit(JSON.stringify({type: "delta", text: "你好", seq: 1}));
    expect(events).toEqual([{type: "delta", text: "你好", seq: 1}]);
  });

  it("close() 调两次不抛异常，底层只关一次、回调只触发一次", () => {
    const onClose = vi.fn();
    const handle = openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: () => {},
      onClose,
      createSocket: fakeFactory,
    });
    const socket = FakeSocket.last();
    socket.open();

    expect(() => {
      handle.close();
      handle.close();
    }).not.toThrow();
    expect(socket.closeCalls).toBe(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("服务端关闭时 onClose 带上 code 与 reason", () => {
    const onClose = vi.fn();
    openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: () => {},
      onClose,
      createSocket: fakeFactory,
    });
    const socket = FakeSocket.last();
    socket.open();

    socket.emitClose(4401, "unauthorized");

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledWith({code: 4401, reason: "unauthorized"});
  });

  it("连接关闭后 send 不抛异常", () => {
    const handle = openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: () => {},
      createSocket: fakeFactory,
    });
    const socket = FakeSocket.last();
    socket.open();
    socket.emitClose(1000, "");

    expect(() => handle.send("你好")).not.toThrow();
    expect(socket.sent).toHaveLength(0);
  });

  it("传输层错误走 onError，不混进 onEvent", () => {
    const onError = vi.fn();
    const events: WsEvent[] = [];
    openWsStream({
      conversationId: "c1",
      token: "t1",
      onEvent: (event) => events.push(event),
      onError,
      createSocket: fakeFactory,
    });
    const socket = FakeSocket.last();
    socket.open();

    socket.emitError();

    expect(onError).toHaveBeenCalledTimes(1);
    expect(events).toHaveLength(0);
  });
});

describe("回放通道", () => {
  it("URL 带 run_id 与 after 游标", () => {
    openWsRunEvents({
      runId: "run 1",
      token: "t1",
      after: 7,
      onEvent: () => {},
      base: "http://127.0.0.1:18765/api/v1",
      createSocket: fakeFactory,
    });
    expect(FakeSocket.last().url).toBe("ws://127.0.0.1:18765/api/v1/ws/runs/run%201/events?token=t1&after=7");
  });

  it("after 缺省按 0 传", () => {
    openWsRunEvents({
      runId: "r1",
      token: "t1",
      onEvent: () => {},
      base: "http://127.0.0.1:18765/api/v1",
      createSocket: fakeFactory,
    });
    expect(FakeSocket.last().url).toContain("after=0");
  });
});
