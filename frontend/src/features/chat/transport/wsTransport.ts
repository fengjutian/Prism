import {readCapabilities, readRetryWait} from "../../../client/runProgress";
import {encodeAttachment} from "../../../api";
import type {StreamHandlers} from "../../../api";
import {notifyPendingApproval} from "../../../desktop/approvalNotifications";
import {openWsStream} from "./wsClient";
import type {WsAttachment, WsEvent, WsSocketFactory, WsStreamHandle} from "./wsClient";

/**
 * WS 传输层：把 WebSocket 帧翻译成 SSE 那套回调。
 *
 * ## 为什么要有这一层
 *
 * 服务端的 WS 帧是**平铺**的 `{"type":"delta","text":"…","seq":3}`，
 * 而 SSE 那边是把 `type` 拆到 `event:` 行、其余字段放 `data:`。
 * 两边的**载荷形状其实一样**（去掉 `type` 就是 SSE 的 data），
 * 所以映射是 1:1 的——前端不用为 WS 重写一套渲染逻辑。
 *
 * ## 什么时候用
 *
 * **SSE 始终是主通道。** WS 要同时满足两个条件才启用：
 *
 * 1. 服务端 `WS_ENABLED=true`（部署属性，前端从 `GET /version` 的 `ws_enabled` 读）；
 * 2. 前端手里**有 token**——WS 握手的凭据只能走 query，
 *    而 cookie 会话模式下前端**故意不把 token 存进 sessionStorage**
 *    （那正是这套机制要消掉的 XSS 窃取面）。
 *
 * 第 2 条不满足时自动走 SSE，不需要用户做任何选择。
 */

/** 去掉协议元字段，只留载荷（与 SSE 的 data 形状一致）。 */
function payloadOf(event: WsEvent): Record<string, unknown> {
  const {type: _type, seq: _seq, ...rest} = event;
  return rest;
}

/**
 * 把一帧 WS 事件派发成对应的回调。
 *
 * 事件名与 SSE 完全一致（`run.started` / `delta` / `reasoning.delta` / `tool.call` /
 * `tool.result` / `tool.log` / `completed` / `stream.end` / `run.waiting_approval` / `error`）。
 * 认不出的事件**静默忽略**——服务端加新事件时不该把前端打挂。
 */
export function dispatchWsEvent(event: WsEvent, handlers: StreamHandlers): void {
  const type = String(event.type ?? "");
  if (type === "run.started") {
    const runId = String(event.run_id ?? "");
    if (typeof event.user_message_id === "string") handlers.onStarted?.(runId, event.user_message_id);
    else handlers.onStarted?.(runId);
  } else if (type === "model.retry_wait") {
    const retry = readRetryWait(event);
    if (retry) handlers.onRetryWait?.(retry);
  } else if (type === "model.turn_started" && typeof event.turn === "number")
    handlers.onModelTurn?.(event.turn, readCapabilities(event.capabilities));
  else if (type === "delta") handlers.onDelta?.(String(event.text ?? ""));
  else if (type === "reasoning.delta") handlers.onReasoningDelta?.(String(event.text ?? ""));
  else if (type === "tool.call") handlers.onToolCall?.(String(event.tool ?? ""));
  else if (type === "tool.result") {
    // 载荷是解析出来的 JSON，字段类型都不确定，先收窄再往外传。
    const renderer = typeof event.renderer === "string" ? event.renderer : undefined;
    const errorCode = typeof event.error_code === "string" ? event.error_code : "";
    const errorMessage = typeof event.error_message === "string" ? event.error_message : "";
    handlers.onToolResult?.(
      String(event.tool ?? ""),
      String(event.status ?? ""),
      event.result,
      renderer,
      errorCode || errorMessage ? {code: errorCode, message: errorMessage} : undefined,
    );
  } else if (type === "run.limit_reached")
    handlers.onLimitReached?.(String(event.reason ?? ""), Number(event.used ?? 0), Number(event.limit ?? 0));
  else if (type === "tool.log")
    handlers.onToolLog?.(String(event.tool ?? ""), String(event.stream ?? ""), String(event.text ?? ""));
  else if (type === "completed") handlers.onCompleted?.(payloadOf(event) as never);
  else if (type === "stream.end")
    handlers.onEnd?.(String(event.status ?? ""), event.reason ? String(event.reason) : undefined);
  else if (type === "run.waiting_approval") {
    notifyPendingApproval(event);
    handlers.onApprovalRequired?.(String(event.approval_id ?? ""), String(event.tool ?? ""));
  } else if (type === "error")
    handlers.onError?.(String(event.code ?? "error"), String(event.message ?? ""), event.resumable === true);
}

export interface WsSendOptions {
  conversationId: string;
  content: string;
  /** 握手用的凭据（走 query）。cookie 会话模式下这里是空串 → 不会走 WS。 */
  token: string;
  handlers: StreamHandlers;
  files?: readonly File[];
  artifactIds?: readonly string[];
  mode?: string;
  /** 注入点（测试用）：覆盖 API 基地址 / 页面 origin / WebSocket 工厂。 */
  base?: string;
  origin?: string;
  createSocket?: WsSocketFactory;
}

/**
 * 用 WS 发一条消息并等这次运行结束。
 *
 * 结束信号：`completed`（跑完）或 `error`（这条消息本身出错）。
 * 连接异常关闭 → **抛错**：上层据此走 SSE 回放把最终结果取回来
 * （与 `sendMessageStream` 的失败语义一致）。
 */
export async function sendMessageOverWs(options: WsSendOptions): Promise<void> {
  const attachments: WsAttachment[] = [];
  for (const file of options.files ?? []) {
    attachments.push(await encodeAttachment(file));
  }
  await new Promise<void>((resolve, reject) => {
    let handle: WsStreamHandle | null = null;
    let settled = false;
    const finish = (error?: unknown) => {
      if (settled) return;
      settled = true;
      try {
        handle?.close();
      } catch {
        /* 已经关了 */
      }
      if (error) reject(error);
      else resolve();
    };
    handle = openWsStream({
      conversationId: options.conversationId,
      token: options.token,
      base: options.base,
      origin: options.origin,
      createSocket: options.createSocket,
      onOpen: () => {
        handle?.send(options.content, options.mode, attachments, options.artifactIds);
      },
      onEvent: (event) => {
        dispatchWsEvent(event, options.handlers);
        const type = String(event.type ?? "");
        // completed = 这次运行跑完；error = 这条消息本身出错（回调已经通知过了）。
        if (type === "completed" || type === "error" || type === "run.waiting_approval") finish();
      },
      onClose: (info) => {
        // 没等到 completed 就断了：当成传输失败，交给上层回放。
        if (settled) return;
        finish(new Error(`WebSocket 连接已关闭（${info.code}${info.reason ? ` ${info.reason}` : ""}）`));
      },
      onError: () => {
        if (settled) return;
        finish(new Error("WebSocket 传输失败"));
      },
    });
  });
}
