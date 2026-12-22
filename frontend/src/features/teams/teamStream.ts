import {getApiBase} from "../../client/config";
import {authedInit, tokenStore} from "../../client/transport";

export async function watchTeam<T>(path: string, signal: AbortSignal, publish: (data: T) => void) {
  const response = await fetch(
    `${getApiBase()}${path}/events`,
    authedInit({signal, headers: {Accept: "text/event-stream"}}, tokenStore.get()),
  );
  if (!response.ok || !response.body || !response.headers.get("content-type")?.includes("text/event-stream"))
    throw new Error("Team event stream unavailable");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  try {
    while (!signal.aborted) {
      const {value, done} = await reader.read();
      if (done) break;
      pending = (pending + decoder.decode(value, {stream: true})).replace(/\r\n/g, "\n");
      let end = pending.indexOf("\n\n");
      while (end >= 0) {
        const frame = pending.slice(0, end);
        pending = pending.slice(end + 2);
        const lines = frame.split("\n");
        if (lines.includes("event: board") && !signal.aborted) {
          const data = lines
            .filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5))
            .join("\n");
          publish(JSON.parse(data) as T);
        }
        end = pending.indexOf("\n\n");
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
