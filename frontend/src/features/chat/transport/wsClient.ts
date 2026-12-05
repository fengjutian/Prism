import {getApiBase} from "../../../client/config";

/**
 * WebSocket 网关的前端客户端。
 *
 * 后端两个端点（`backend/app/api/ws_routes.py`）：
 * - `WS /api/v1/ws/stream?token=<凭据>&conversation_id=<id>`：发消息 + 收事件；
 * - `WS /api/v1/ws/runs/{run_id}/events?token=<凭据>&after=<游标>`：回放已落库事件。
 *
 * **凭据只能走 query**：浏览器的 `WebSocket` API 不能自定义请求头 →
 * token 会进 access log 与浏览器历史，这是已知取舍（后端文档写明了）。
 *
 * 三条硬约定：
 * 1. **不重连**：后端「断开只退订、不取消运行」，重连策略由上层决定；
 * 2. **脏帧只丢自己**：收到非法 JSON 只忽略这一帧，不能把整条连接打死；
 * 3. **close 幂等 / send 不崩**：连接已关时 send 静默忽略，close 调两次不抛异常。
 *
 * URL 构造与 WebSocket 工厂都可注入（`base` / `origin` / `createSocket`），
 * 所以模块顶层不碰 `window`，node 环境也能跑测试。
 */

/** 服务端 → 客户端的事件字典：平铺 JSON，额外带一个 `seq`。 */
export type WsEvent = Record<string, unknown>;

/** 客户端 → 服务端的附件（base64），与服务端 `MessageCreate.attachments` 同形。 */
export interface WsAttachment {
  filename: string;
  data_base64: string;
}

/** 关闭信息：RFC 6455 的 code + reason（握手被拒是 1008 / 4401 / 4403）。 */
export interface WsCloseInfo {
  code: number;
  reason: string;
}

/**
 * 本模块用到的最小 WebSocket 形状：只列用到的成员，测试可注入假实现。
 * 浏览器的 `WebSocket` 天然满足它（DOM 里的 handler 类型更宽）。
 */
export interface WsSocket {
  send(data: string): void;
  close(code?: number, reason?: string): void;
  onopen: ((event: Event) => void) | null;
  onmessage: ((event: MessageEvent) => void) | null;
  onclose: ((event: CloseEvent) => void) | null;
  onerror: ((event: Event) => void) | null;
}

/** WebSocket 工厂：默认用浏览器全局，测试注入假实现。 */
export type WsSocketFactory = (url: string) => WsSocket;

/** URL 构造的可注入点。 */
export interface WsUrlOptions {
  /** 覆盖 API 基地址（默认 `getApiBase()`）：相对 `/api/v1` 或绝对 `http://host:port/api/v1`。 */
  base?: string;
  /** 覆盖页面 origin（只在相对 base 时用到，默认 `window.location.origin`）。 */
  origin?: string;
}

/** 主通道（发消息 + 收事件）的打开参数。 */
export interface WsStreamOptions {
  conversationId: string;
  token: string;
  /** 服务端事件的回调：平铺字典，含 `type` 与 `seq`。 */
  onEvent: (event: WsEvent) => void;
  onOpen?: () => void;
  onClose?: (info: WsCloseInfo) => void;
  /** 传输层错误（服务端的 `{"type":"error"}` 事件走 onEvent，不走这里）。 */
  onError?: (error: Event) => void;
  /** 注入点：覆盖 API 基地址。 */
  base?: string;
  /** 注入点：覆盖页面 origin。 */
  origin?: string;
  /** 注入点：自定义 WebSocket 工厂。 */
  createSocket?: WsSocketFactory;
}

/** 回放通道（订阅已存在的运行）的打开参数。 */
export interface WsRunEventsOptions {
  runId: string;
  token: string;
  /** 落库序号游标：只回放 `seq > after` 的事件。 */
  after?: number;
  onEvent: (event: WsEvent) => void;
  onOpen?: () => void;
  onClose?: (info: WsCloseInfo) => void;
  onError?: (error: Event) => void;
  base?: string;
  origin?: string;
  createSocket?: WsSocketFactory;
}

/** 主通道句柄。 */
export interface WsStreamHandle {
  /**
   * 发一条消息。握手未完成时先排队，握手完成后自动发出；
   * 连接已关闭时静默忽略（不抛异常）。
   */
  send(
    content: string,
    mode?: string,
    attachments?: readonly WsAttachment[],
    artifactIds?: readonly string[],
  ): void;
  /** 关闭连接（幂等）。 */
  close(): void;
}

/** 回放通道句柄：只能收，不能发（服务端只接受 `type=message` 的帧）。 */
export interface WsRunEventsHandle {
  close(): void;
}

/** 相对 base 时的页面 origin；node 环境没有 window，返回空串。 */
function defaultOrigin(): string {
  if (typeof window === "undefined") return "";
  return window.location?.origin ?? "";
}

/** http → ws，https → wss，其余部分原样保留。 */
function toWsOrigin(origin: string): string {
  if (/^https:\/\//i.test(origin)) return `wss://${origin.slice(8)}`;
  if (/^http:\/\//i.test(origin)) return `ws://${origin.slice(7)}`;
  return origin;
}

/** 拼路径：base 结尾的斜杠去掉，path 补上开头的斜杠。 */
function joinPath(base: string, path: string): string {
  const left = base.replace(/\/+$/, "");
  const right = path.startsWith("/") ? path : `/${path}`;
  return `${left}${right}`;
}

/**
 * 拼 WebSocket 地址。
 *
 * 两种 base 形态：
 * - 相对 `/api/v1`（浏览器构建）→ 用页面 origin 换协议（http→ws / https→wss）；
 * - 绝对 `http://host:port/api/v1`（桌面端）→ 只把协议换成 ws / wss，其余不变。
 *
 * query 的键与值都过 `encodeURIComponent`——token 里可能有 `+` `/` `=`。
 */
export function buildWsUrl(
  path: string,
  params: Record<string, string> = {},
  options: WsUrlOptions = {},
): string {
  const base = options.base ?? getApiBase();
  let url: string;
  if (base.startsWith("/")) {
    const origin = options.origin ?? defaultOrigin();
    if (!origin) throw new Error("相对 API 基地址需要页面 origin（请注入 options.origin）");
    url = `${toWsOrigin(origin)}${joinPath(base, path)}`;
  } else {
    const parsed = new URL(base);
    parsed.protocol = parsed.protocol === "https:" ? "wss:" : "ws:";
    parsed.pathname = joinPath(parsed.pathname, path);
    parsed.search = "";
    parsed.hash = "";
    url = parsed.toString();
  }
  const query = Object.entries(params)
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(value)}`)
    .join("&");
  return query ? `${url}?${query}` : url;
}

/** 默认工厂：浏览器全局的 WebSocket。 */
function defaultCreateSocket(url: string): WsSocket {
  if (typeof WebSocket === "undefined") throw new Error("当前环境没有 WebSocket 实现");
  return new WebSocket(url);
}

interface WsHandlers {
  onEvent: (event: WsEvent) => void;
  onOpen?: () => void;
  onClose?: (info: WsCloseInfo) => void;
  onError?: (error: Event) => void;
}

/** 底层连接：状态机 + 帧收发。 */
function connectWs(url: string, handlers: WsHandlers, createSocket?: WsSocketFactory) {
  const socket = (createSocket ?? defaultCreateSocket)(url);
  let state: "connecting" | "open" | "closed" = "connecting";
  let closeNotified = false;
  const queued: string[] = [];

  const notifyClose = (code: number, reason: string) => {
    state = "closed";
    queued.length = 0;
    if (closeNotified) return;
    closeNotified = true;
    handlers.onClose?.({code, reason});
  };

  socket.onopen = () => {
    state = "open";
    // 先把排队的帧发出去，再通知上层——否则上层在 onOpen 里发的消息会插到前面。
    const pending = queued.splice(0, queued.length);
    for (const frame of pending) {
      try {
        socket.send(frame);
      } catch {
        /* 关闭途中发送失败：忽略 */
      }
    }
    handlers.onOpen?.();
  };

  socket.onmessage = (event) => {
    const data = event.data;
    // 服务端只发文本帧；其它类型的帧不是协议的一部分，直接忽略。
    if (typeof data !== "string") return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(data);
    } catch {
      // 非法 JSON：只丢这一帧，连接继续用。
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return;
    handlers.onEvent(parsed as WsEvent);
  };

  socket.onclose = (event) => {
    notifyClose(event.code ?? 1006, event.reason ?? "");
  };

  socket.onerror = (event) => {
    handlers.onError?.(event);
  };

  return {
    /** 发一帧原始文本。已关闭 → 静默忽略；未握手 → 排队。 */
    sendFrame(frame: string): void {
      if (state === "closed") return;
      if (state === "connecting") {
        queued.push(frame);
        return;
      }
      try {
        socket.send(frame);
      } catch {
        /* 连接已关：忽略，不把异常抛给调用方 */
      }
    },
    /** 关闭（幂等）：底层只关一次。 */
    close(): void {
      if (state === "closed") return;
      state = "closed";
      queued.length = 0;
      try {
        socket.close();
      } catch {
        /* 已经关了：忽略 */
      }
    },
  };
}

/**
 * 打开主通道：`WS /api/v1/ws/stream?token=…&conversation_id=…`。
 *
 * 收事件：`{"type":"delta","text":"…","seq":3}` 这类平铺字典，从 `onEvent` 出来。
 * 发消息：`{"type":"message","content":"…"}`（`mode` / `attachments` 可选）。
 */
export function openWsStream(options: WsStreamOptions): WsStreamHandle {
  const url = buildWsUrl(
    "/ws/stream",
    {
      token: options.token,
      conversation_id: options.conversationId,
    },
    {base: options.base, origin: options.origin},
  );
  const connection = connectWs(
    url,
    {
      onEvent: options.onEvent,
      onOpen: options.onOpen,
      onClose: options.onClose,
      onError: options.onError,
    },
    options.createSocket,
  );
  return {
    send(content, mode, attachments, artifactIds) {
      const frame: Record<string, unknown> = {type: "message", content};
      if (mode) frame.mode = mode;
      if (attachments?.length) frame.attachments = attachments;
      if (artifactIds?.length) frame.artifact_ids = artifactIds;
      connection.sendFrame(JSON.stringify(frame));
    },
    close() {
      connection.close();
    },
  };
}

/**
 * 打开回放通道：`WS /api/v1/ws/runs/{run_id}/events?token=…&after=…`。
 *
 * 增量文本不落库，所以回放拿不回断流前已流出的那段文字，只有生命周期事件与最终消息。
 */
export function openWsRunEvents(options: WsRunEventsOptions): WsRunEventsHandle {
  const url = buildWsUrl(
    `/ws/runs/${encodeURIComponent(options.runId)}/events`,
    {
      token: options.token,
      after: String(options.after ?? 0),
    },
    {base: options.base, origin: options.origin},
  );
  const connection = connectWs(
    url,
    {
      onEvent: options.onEvent,
      onOpen: options.onOpen,
      onClose: options.onClose,
      onError: options.onError,
    },
    options.createSocket,
  );
  return {
    close() {
      connection.close();
    },
  };
}
