import {it, expect, vi} from "vitest";
import {watchTeam} from "./teamStream";

vi.mock("../../client/config", () => ({getApiBase: () => "/api/v1"}));
vi.mock("../../client/transport", () => ({
  authedInit: (init: RequestInit) => init,
  tokenStore: {get: () => ""},
}));

it("streams split Unicode board frames and skips keepalives", async () => {
  const bytes = new TextEncoder().encode(
    'event: board\r\ndata: {"text":"成员"}\r\n\r\n: heartbeat\n\nevent: board\ndata: {"text":"完成"}\n\n',
  );
  const stream = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
      controller.close();
    },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(stream, {headers: {"Content-Type": "text/event-stream"}})),
  );
  try {
    const values: unknown[] = [];
    await watchTeam("/sessions/s", new AbortController().signal, (event) => values.push(event));
    expect(values).toEqual([{text: "成员"}, {text: "完成"}]);
  } finally {
    vi.unstubAllGlobals();
  }
});
