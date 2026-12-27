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
    const fetchMock = vi.fn(async () => new Response(body, {status: 200}));
    vi.stubGlobal("fetch", fetchMock);

    const events: unknown[] = [];
    const stop = subscribeNetworkEvents({onEvent: (event) => events.push(event)});
    await vi.waitFor(() => expect(events).toHaveLength(1));
    stop();

    expect(events[0]).toMatchObject({id: "event-1", host: "denied.example", port: 443});
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect((init.headers as Record<string, string>).Accept).toBe("text/event-stream");
  });
});
