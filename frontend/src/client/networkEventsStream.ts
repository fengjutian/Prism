import type {NetworkEgressEvent} from "../types";
import {getApiBase} from "./config";
import {authedInit, tokenStore} from "./transport";

export interface NetworkEventStreamHandlers {
  onEvent(event: NetworkEgressEvent): void;
  onError?(error: unknown): void;
}

export interface NetworkEventStreamOptions {
  reconnect?: boolean;
  initialRetryMs?: number;
  runId?: string;
  toolName?: string;
  host?: string;
}

function streamUrl(options: NetworkEventStreamOptions): string {
  const params = new URLSearchParams();
  if (options.runId) params.set("run_id", options.runId);
  if (options.toolName) params.set("tool_name", options.toolName);
  if (options.host) params.set("host", options.host);
  const query = params.toString();
  return `${getApiBase()}/network-egress-events/stream${query ? `?${query}` : ""}`;
}

function parseNetworkEvent(block: string): NetworkEgressEvent | null {
  let eventName = "message";
  let data = "";
  for (const line of block.replace(/\r/g, "").split("\n")) {
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (eventName !== "network.egress.denied" || !data) return null;
  try {
    const parsed = JSON.parse(data) as Partial<NetworkEgressEvent>;
    return typeof parsed.id === "string" ? (parsed as NetworkEgressEvent) : null;
  } catch {
    return null;
  }
}

/**
 * Read the network event SSE stream with a normal authenticated fetch.
 *
 * EventSource would be simpler, but it cannot send the Authorization header
 * used by this application. The parser mirrors the chat stream transport.
 * On disconnect the connection is re-established with Last-Event-ID and a
 * bounded exponential backoff.
 */
export function subscribeNetworkEvents(
  handlers: NetworkEventStreamHandlers,
  options: NetworkEventStreamOptions = {},
): () => void {
  const controller = new AbortController();
  const initialRetryMs = options.initialRetryMs ?? 1000;
  let stopped = false;
  let lastEventId = "";
  let retryMs = initialRetryMs;
  let reportedError = false;

  const run = async () => {
    while (!stopped) {
      try {
        const headers: Record<string, string> = {Accept: "text/event-stream"};
        if (lastEventId) headers["Last-Event-ID"] = lastEventId;
        const response = await fetch(
          streamUrl(options),
          authedInit({signal: controller.signal, headers}, tokenStore.get()),
        );
        if (!response.ok || !response.body) {
          throw new Error(`network event stream failed: HTTP ${response.status}`);
        }
        reportedError = false;
        retryMs = initialRetryMs;
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (!stopped) {
          const {done, value} = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, {stream: true});
          let boundary = buffer.indexOf("\n\n");
          while (boundary >= 0) {
            const event = parseNetworkEvent(buffer.slice(0, boundary));
            buffer = buffer.slice(boundary + 2);
            if (event) {
              lastEventId = event.id;
              handlers.onEvent(event);
            }
            boundary = buffer.indexOf("\n\n");
          }
        }
      } catch (error) {
        if (stopped) return;
        if (!reportedError) {
          handlers.onError?.(error);
          reportedError = true;
        }
      }
      if (stopped || options.reconnect === false) return;
      await new Promise((resolve) => setTimeout(resolve, retryMs));
      retryMs = Math.min(retryMs * 2, 15000);
    }
  };

  void run();

  return () => {
    stopped = true;
    controller.abort();
  };
}
