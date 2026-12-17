import type {TerminalCommandResult, TerminalSessionCommandResult} from "../types";
import {getApiBase} from "./config";
import {ApiError, authedInit, describeError, tokenStore} from "./transport";

export type TerminalStreamHandlers = {
  onLog?: (stream: string, text: string) => void;
};

type TerminalStreamResult = TerminalCommandResult | TerminalSessionCommandResult;

function handleChunk(chunk: string, handlers: TerminalStreamHandlers): TerminalStreamResult | null {
  let event = "message";
  let data = "";
  for (const line of chunk.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return null;

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(data) as Record<string, unknown>;
  } catch {
    return null;
  }

  if (event === "log") {
    handlers.onLog?.(String(payload.stream ?? "stdout"), String(payload.text ?? ""));
    return null;
  }
  if (event === "completed") {
    const result = payload.result;
    if (result && typeof result === "object") return result as TerminalStreamResult;
    return null;
  }
  if (event === "error") {
    throw new ApiError(
      String(payload.message ?? "终端执行失败"),
      Number(payload.status ?? 0),
      "",
      String(payload.code ?? "error"),
    );
  }
  return null;
}

async function consumeSse(
  body: ReadableStream<Uint8Array>,
  handlers: TerminalStreamHandlers,
): Promise<TerminalStreamResult> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: TerminalStreamResult | null = null;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, {stream: true});
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const next = handleChunk(buffer.slice(0, boundary), handlers);
        if (next) result = next;
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");
      }
    }
    if (buffer.trim()) {
      const next = handleChunk(buffer, handlers);
      if (next) result = next;
    }
  } finally {
    reader.releaseLock();
  }
  if (!result) throw new ApiError("终端流式响应未返回结果", 0);
  return result;
}

async function postStream(
  path: string,
  payload: Record<string, unknown>,
  handlers: TerminalStreamHandlers,
  signal?: AbortSignal,
): Promise<TerminalStreamResult> {
  const res = await fetch(
    `${getApiBase()}${path}`,
    authedInit(
      {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload),
        signal,
      },
      tokenStore.get(),
    ),
  );
  if (!res.ok) throw new ApiError(await describeError(res), res.status);
  if (!res.body) throw new ApiError("当前环境不支持流式响应", 0);
  return consumeSse(res.body, handlers);
}

/** SSE 流式执行白名单命令；中止 signal 会取消请求，服务端也会收掉子进程。 */
export function terminalExecStream(
  command: string,
  timeoutSeconds: number | null,
  handlers: TerminalStreamHandlers = {},
  signal?: AbortSignal,
): Promise<TerminalCommandResult> {
  return postStream(
    "/terminal/exec/stream",
    {command, timeout_seconds: timeoutSeconds},
    handlers,
    signal,
  ) as Promise<TerminalCommandResult>;
}

/** 在会话工作区里执行并流式输出。 */
export function terminalSessionExecStream(
  sessionId: string,
  command: string,
  timeoutSeconds: number | null,
  handlers: TerminalStreamHandlers = {},
  signal?: AbortSignal,
): Promise<TerminalSessionCommandResult> {
  return postStream(
    `/terminal/sessions/${encodeURIComponent(sessionId)}/exec/stream`,
    {command, timeout_seconds: timeoutSeconds},
    handlers,
    signal,
  ) as Promise<TerminalSessionCommandResult>;
}
