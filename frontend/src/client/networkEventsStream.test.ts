import {afterEach, describe, expect, it, vi} from "vitest";
import {subscribeNetworkEvents} from "./networkEventsStream";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("network event SSE", () => {
  it("parses a network.egress.denied frame with the authenticated fetch transport", async () => {
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            'event: network.egress.denied\ndata: {"id":"event-1","host":"denied.example","port":443}\n\n',
          ),
        );
        controller.close();
      },
    });
    const fetchMock = vi.fn(async (_input: string, _init?: RequestInit) => new Response(body, {status: 200}));
    vi.stubGlobal("fetch", fetchMock);

    const events: unknown[] = [];
    const stop = subscribeNetworkEvents({onEvent: (event) => events.push(event)}, {reconnect: false});
    await vi.waitFor(() => expect(events).toHaveLength(1));
    stop();

    expect(events[0]).toMatchObject({id: "event-1", host: "denied.example", port: 443});
    const call = fetchMock.mock.calls[0];
    if (!call) throw new Error("fetch was not called");
    const init = call[1] as RequestInit;
    expect((init.headers as Record<string, string>).Accept).toBe("text/event-stream");
  });

  it("passes host, tool and run filters to the SSE endpoint", async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.close();
      },
    });
    const fetchMock = vi.fn(async (_input: string, _init?: RequestInit) => new Response(body, {status: 200}));
    vi.stubGlobal("fetch", fetchMock);

    const stop = subscribeNetworkEvents(
      {onEvent: () => undefined},
      {reconnect: false, host: "denied.example", toolName: "run_shell", runId: "run-1"},
    );
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    stop();

    const url = fetchMock.mock.calls[0]?.[0] ?? "";
    expect(url).toContain("host=denied.example");
    expect(url).toContain("tool_name=run_shell");
    expect(url).toContain("run_id=run-1");
  });

  it("reconnects with Last-Event-ID after the stream closes", async () => {
    const encoder = new TextEncoder();
    const first = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode('event: network.egress.denied\ndata: {"id":"event-1","host":"a.example"}\n\n'),
        );
        controller.close();
      },
    });
    const second = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode('event: network.egress.denied\ndata: {"id":"event-2","host":"b.example"}\n\n'),
        );
      },
    });
    const fetchMock = vi.fn(async (_input: string, _init?: RequestInit) => {
      const body = fetchMock.mock.calls.length === 1 ? first : second;
      return new Response(body, {status: 200});
    });
    vi.stubGlobal("fetch", fetchMock);

    const events: unknown[] = [];
    const stop = subscribeNetworkEvents({onEvent: (event) => events.push(event)}, {initialRetryMs: 0});
    await vi.waitFor(() => expect(events).toHaveLength(2));
    stop();

    expect(events[1]).toMatchObject({id: "event-2", host: "b.example"});
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const secondCall = fetchMock.mock.calls[1];
    if (!secondCall) throw new Error("reconnect fetch was not called");
    const init = secondCall[1] as RequestInit;
    expect((init.headers as Record<string, string>)["Last-Event-ID"]).toBe("event-1");
  });
});
