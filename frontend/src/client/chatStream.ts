import {readCapabilities, readRetryWait, type RetryWait, type RunCapabilities} from "./runProgress";
import {notifyPendingApproval} from "../desktop/approvalNotifications";
import type {Message} from "../types";
import {getApiBase} from "./config";
import {ApiError, authedInit, describeError, tokenStore} from "./transport";

export interface StreamHandlers {
  onStarted?(runId: string, userMessageId?: string): void;
  onRetryWait?(retry: RetryWait): void;
  onModelTurn?(turn: number, capabilities?: RunCapabilities): void;
  onDelta?(text: string): void;
  /** 模型的增量思考文本；与正文分开显示，不进入最终回答。 */
  onReasoningDelta?(text: string): void;
  onToolCall?(tool: string): void;
  /** result 是工具的原始返回值；renderer 是插件声明的渲染器名（空串＝默认渲染器）。 */
  onToolResult?(
    tool: string,
    status: string,
    result?: unknown,
    renderer?: string,
    error?: {code: string; message: string},
  ): void;
  onToolLog?(tool: string, stream: string, text: string): void;
  onLimitReached?(reason: string, used: number, limit: number): void;
  onCompleted?(payload: {run_id: string; user_message: Message; assistant_message: Message}): void;
  onEnd?(status: string, reason?: string): void;
  onApprovalRequired?(approvalId: string, tool: string): void;
  onError?(code: string, message: string, resumable?: boolean): void;
}

function handleSseChunk(chunk: string, handlers: StreamHandlers) {
  let event = "message";
  let data = "";
  for (const line of chunk.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return;

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(data) as Record<string, unknown>;
  } catch {
    return;
  }

  if (event === "run.started") {
    const runId = String(payload.run_id ?? "");
    if (typeof payload.user_message_id === "string") handlers.onStarted?.(runId, payload.user_message_id);
    else handlers.onStarted?.(runId);
  } else if (event === "model.retry_wait") {
    const retry = readRetryWait(payload);
    if (retry) handlers.onRetryWait?.(retry);
  } else if (event === "model.turn_started" && typeof payload.turn === "number")
    handlers.onModelTurn?.(payload.turn, readCapabilities(payload.capabilities));
  else if (event === "delta") handlers.onDelta?.(String(payload.text ?? ""));
  else if (event === "reasoning.delta") handlers.onReasoningDelta?.(String(payload.text ?? ""));
  else if (event === "tool.call") handlers.onToolCall?.(String(payload.tool ?? ""));
  else if (event === "tool.result") {
    // payload 是解析出来的 JSON，字段类型都不确定，先收窄再往外传。
    const renderer = typeof payload.renderer === "string" ? payload.renderer : undefined;
    const errorCode = typeof payload.error_code === "string" ? payload.error_code : "";
    const errorMessage = typeof payload.error_message === "string" ? payload.error_message : "";
    handlers.onToolResult?.(
      String(payload.tool ?? ""),
      String(payload.status ?? ""),
      payload.result,
      renderer,
      errorCode || errorMessage ? {code: errorCode, message: errorMessage} : undefined,
    );
  } else if (event === "run.limit_reached")
    handlers.onLimitReached?.(
      String(payload.reason ?? ""),
      Number(payload.used ?? 0),
      Number(payload.limit ?? 0),
    );
  else if (event === "tool.log")
    handlers.onToolLog?.(
      String(payload.tool ?? ""),
      String(payload.stream ?? ""),
      String(payload.text ?? ""),
    );
  else if (event === "completed") handlers.onCompleted?.(payload as never);
  else if (event === "stream.end")
    handlers.onEnd?.(String(payload.status ?? ""), payload.reason ? String(payload.reason) : undefined);
  else if (event === "run.waiting_approval") {
    notifyPendingApproval(payload);
    handlers.onApprovalRequired?.(String(payload.approval_id ?? ""), String(payload.tool ?? ""));
  } else if (event === "error")
    handlers.onError?.(
      String(payload.code ?? "error"),
      String(payload.message ?? ""),
      payload.resumable === true,
    );
}

async function consumeSse(body: ReadableStream<Uint8Array>, handlers: StreamHandlers): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, {stream: true});
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      handleSseChunk(buffer.slice(0, boundary), handlers);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) handleSseChunk(buffer, handlers);
}

/**
 * 以 SSE 流式发送消息。
 * 注意：这里不能用 EventSource（它只支持 GET 且不能带 Authorization 头），
 * 因此用 fetch + ReadableStream 自己解析。
 */
export function encodeAttachment(file: File): Promise<{filename: string; data_base64: string}> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({filename: file.name, data_base64: String(reader.result).split(",", 2)[1]});
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

export async function sendMessageStream(
  conversationId: string,
  content: string,
  handlers: StreamHandlers,
  files: readonly File[] = [],
  artifactIds?: readonly string[],
): Promise<void> {
  const key = tokenStore.get();
  const attachments = files.length ? await Promise.all(files.map(encodeAttachment)) : undefined;
  const res = await fetch(
    `${getApiBase()}/conversations/${conversationId}/messages/stream`,
    authedInit(
      {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({content, attachments, artifact_ids: artifactIds}),
      },
      key,
    ),
  );
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  if (!res.body) throw new ApiError("当前环境不支持流式响应", 0);
  await consumeSse(res.body, handlers);
}

/**
 * 断线续传：按游标回放某次运行的事件。
 * 服务端会一直跟随到运行结束（或超时），因此这里可能等待较久。
 */
export async function resumeRunStream(runId: string, handlers: StreamHandlers, after = 0): Promise<void> {
  const key = tokenStore.get();
  const res = await fetch(
    `${getApiBase()}/runs/${runId}/events/stream?after=${after}`,
    authedInit(undefined, key),
  );
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  if (!res.body) throw new ApiError("当前环境不支持流式响应", 0);
  await consumeSse(res.body, handlers);
}
