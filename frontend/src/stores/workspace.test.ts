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

/** 评测 runner 建的 Agent：名字以 `eval:` 开头，后端回 `is_eval: true`。 */
function evalAgent(id: string): Agent {
  return {...agent(id, `eval:tools:${id}`), is_eval: true};
}

function page(items: Agent[]) {
  return {items, total: items.length, limit: 200, offset: 0};
}

describe("workspace store", () => {
  beforeEach(() => {
    useWorkspace.setState({
      agents: [],
      evalAgents: [],
      showEvalAgents: false,
      activeAgentId: null,
      loading: false,
      loaded: false,
    });
  });

  it("loads agents and selects the first one", async () => {
    mocks.agents.mockResolvedValue(page([agent("a1"), agent("a2")]));

    await useWorkspace.getState().load();

    expect(useWorkspace.getState().agents).toHaveLength(2);
    expect(useWorkspace.getState().activeAgentId).toBe("a1");
    expect(useWorkspace.getState().loaded).toBe(true);
  });

  it("keeps eval agents apart and never auto-selects them", async () => {
    mocks.agents.mockResolvedValue(page([evalAgent("e1"), agent("a1")]));

    await useWorkspace.getState().load();

    const state = useWorkspace.getState();
    expect(state.agents.map((item) => item.id)).toEqual(["a1"]);
    expect(state.evalAgents.map((item) => item.id)).toEqual(["e1"]);
    expect(state.activeAgentId).toBe("a1");
    expect(state.showEvalAgents).toBe(false);
  });

  it("drops an eval selection when the group is collapsed", async () => {
    useWorkspace.setState({
      agents: [agent("a1")],
      evalAgents: [evalAgent("e1")],
      showEvalAgents: true,
      activeAgentId: "e1",
    });

    useWorkspace.getState().toggleEvalAgents();

    expect(useWorkspace.getState().showEvalAgents).toBe(false);
    expect(useWorkspace.getState().activeAgentId).toBe("a1");
  });

  it("keeps the current selection when it still exists", async () => {
    useWorkspace.setState({ activeAgentId: "a2" });
    mocks.agents.mockResolvedValue(page([agent("a1"), agent("a2")]));

    await useWorkspace.getState().load();

    expect(useWorkspace.getState().activeAgentId).toBe("a2");
  });

  it("upserts without duplicating agents", () => {
    useWorkspace.setState({ agents: [agent("a1", "old")] });

    useWorkspace.getState().upsert(agent("a1", "new"));
    useWorkspace.getState().upsert(agent("a2"));

    expect(useWorkspace.getState().agents.map((item) => item.name)).toEqual(["new", "a2"]);
  });

  it("upserts eval agents into their own bucket", () => {
    useWorkspace.getState().upsert(evalAgent("e1"));

    expect(useWorkspace.getState().agents).toHaveLength(0);
    expect(useWorkspace.getState().evalAgents.map((item) => item.id)).toEqual(["e1"]);
  });

  it("creates an agent and makes it active", async () => {
    mocks.createAgent.mockResolvedValue(agent("a9", "fresh"));

    const created = await useWorkspace.getState().create("fresh");

    expect(created?.id).toBe("a9");
    expect(useWorkspace.getState().activeAgentId).toBe("a9");
    expect(useWorkspace.getState().agents).toHaveLength(1);
  });
});
