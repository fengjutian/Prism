import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  agents: vi.fn(),
  createAgent: vi.fn(),
}));

vi.mock("../api", () => ({
  api: { agents: mocks.agents, createAgent: mocks.createAgent },
  ApiError: class ApiError extends Error {
    readonly status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
}));

import type { Agent } from "../types";
import { useWorkspace } from "./workspace";

function agent(id: string, name = id): Agent {
  return {
    id,
    name,
    description: null,
    system_prompt: "prompt",
    model: "gpt-4o-mini",
    supports_image_input: false,
    skill_names: [],
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  };
}

describe("workspace store", () => {
  beforeEach(() => {
    useWorkspace.setState({ agents: [], activeAgentId: null, loading: false, loaded: false });
  });

  it("loads agents and selects the first one", async () => {
    mocks.agents.mockResolvedValue({ items: [agent("a1"), agent("a2")], total: 2, limit: 200, offset: 0 });

    await useWorkspace.getState().load();

    expect(useWorkspace.getState().agents).toHaveLength(2);
    expect(useWorkspace.getState().activeAgentId).toBe("a1");
    expect(useWorkspace.getState().loaded).toBe(true);
  });

  it("keeps the current selection when it still exists", async () => {
    useWorkspace.setState({ activeAgentId: "a2" });
    mocks.agents.mockResolvedValue({ items: [agent("a1"), agent("a2")], total: 2, limit: 200, offset: 0 });

    await useWorkspace.getState().load();

    expect(useWorkspace.getState().activeAgentId).toBe("a2");
  });

  it("upserts without duplicating agents", () => {
    useWorkspace.setState({ agents: [agent("a1", "old")] });

    useWorkspace.getState().upsert(agent("a1", "new"));
    useWorkspace.getState().upsert(agent("a2"));

    expect(useWorkspace.getState().agents.map((item) => item.name)).toEqual(["new", "a2"]);
  });

  it("creates an agent and makes it active", async () => {
    mocks.createAgent.mockResolvedValue(agent("a9", "fresh"));

    const created = await useWorkspace.getState().create("fresh");

    expect(created?.id).toBe("a9");
    expect(useWorkspace.getState().activeAgentId).toBe("a9");
    expect(useWorkspace.getState().agents).toHaveLength(1);
  });
});
