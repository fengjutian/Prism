import type {NetworkEgressEvent} from "../types";
import {getApiBase} from "./config";
import {authedInit, tokenStore} from "./transport";

export interface NetworkEventStreamHandlers {
  onEvent(event: NetworkEgressEvent): void;
  onError?(error: unknown): void;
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
 */
export function subscribeNetworkEvents(handlers: NetworkEventStreamHandlers): () => void {
  const controller = new AbortController();
  let stopped = false;

  const run = async () => {
    const response = await fetch(
      `${getApiBase()}/network-egress-events/stream`,
      authedInit({signal: controller.signal, headers: {Accept: "text/event-stream"}}, tokenStore.get()),
    );
    if (!response.ok || !response.body) {
      throw new Error(`network event stream failed: HTTP ${response.status}`);
    }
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
        if (event) handlers.onEvent(event);
        boundary = buffer.indexOf("\n\n");
      }
    }
  };

  void run().catch((error) => {
    if (!stopped) handlers.onError?.(error);
  });

  return () => {
    stopped = true;
    controller.abort();
  };
}
