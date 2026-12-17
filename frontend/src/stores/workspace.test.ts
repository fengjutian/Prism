import {beforeEach, describe, expect, it, vi} from "vitest";

const mocks = vi.hoisted(() => ({
  agents: vi.fn(),
  createAgent: vi.fn(),
}));

vi.mock("../api", () => ({
  api: {agents: mocks.agents, createAgent: mocks.createAgent},
  ApiError: class ApiError extends Error {
    readonly status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
}));

import type {Agent} from "../types";
import {AGENT_ORDER_STORAGE_KEY, useWorkspace} from "./workspace";

function agent(id: string, name = id, createdAt = "2026-12-01T00:00:00Z"): Agent {
  return {
    id,
    name,
    description: null,
    system_prompt: "prompt",
    model: "gpt-4o-mini",
    supports_image_input: false,
    skill_names: [],
    created_at: createdAt,
    updated_at: createdAt,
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
    localStorage.clear();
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
    useWorkspace.setState({activeAgentId: "a2"});
    mocks.agents.mockResolvedValue(page([agent("a1"), agent("a2")]));

    await useWorkspace.getState().load();

    expect(useWorkspace.getState().activeAgentId).toBe("a2");
  });

  it("upserts without duplicating agents", () => {
    useWorkspace.setState({agents: [agent("a1", "old", "2026-12-02T00:00:00Z")]});

    useWorkspace.getState().upsert(agent("a1", "new", "2026-12-02T00:00:00Z"));
    useWorkspace.getState().upsert(agent("a2", "a2", "2026-12-01T00:00:00Z"));

    expect(useWorkspace.getState().agents.map((item) => item.name)).toEqual(["new", "a2"]);
  });

  it("keeps the list newest-first even when the API hands back the old one first", async () => {
    mocks.agents.mockResolvedValue(
      page([agent("old", "old", "2026-11-01T00:00:00Z"), agent("new", "new", "2026-12-02T00:00:00Z")]),
    );

    await useWorkspace.getState().load();

    expect(useWorkspace.getState().agents.map((item) => item.id)).toEqual(["new", "old"]);
    expect(useWorkspace.getState().activeAgentId).toBe("new");
  });

  it("puts an agent that shows up later at the front, and edits in place", () => {
    useWorkspace.setState({
      agents: [agent("a1", "a1", "2026-12-02T00:00:00Z"), agent("a0", "a0", "2026-11-01T00:00:00Z")],
    });

    useWorkspace.getState().upsert(agent("a2", "a2", "2026-12-03T00:00:00Z"));
    useWorkspace.getState().upsert(agent("a0", "a0 renamed", "2026-11-01T00:00:00Z"));

    expect(useWorkspace.getState().agents.map((item) => item.name)).toEqual(["a2", "a1", "a0 renamed"]);
  });

  it("upserts eval agents into their own bucket", () => {
    useWorkspace.getState().upsert(evalAgent("e1"));

    expect(useWorkspace.getState().agents).toHaveLength(0);
    expect(useWorkspace.getState().evalAgents.map((item) => item.id)).toEqual(["e1"]);
  });

  it("creates an agent and makes it active", async () => {
    useWorkspace.setState({agents: [agent("a1", "a1", "2026-12-02T00:00:00Z")]});
    mocks.createAgent.mockResolvedValue(agent("a9", "fresh", "2026-12-05T00:00:00Z"));

    const created = await useWorkspace.getState().create("fresh");

    expect(created?.id).toBe("a9");
    expect(useWorkspace.getState().activeAgentId).toBe("a9");
    // 新建的排在最前面，横向轨道才不用翻到最后才看得到。
    expect(useWorkspace.getState().agents.map((item) => item.id)).toEqual(["a9", "a1"]);
  });

  it("reorders agents around the drop target and persists the new order", () => {
    useWorkspace.setState({
      agents: [agent("a1"), agent("a2"), agent("a3")],
    });

    useWorkspace.getState().moveAgent("a3", "a1", "before");
    expect(useWorkspace.getState().agents.map((item) => item.id)).toEqual(["a3", "a1", "a2"]);

    useWorkspace.getState().moveAgent("a3", "a2", "after");
    expect(useWorkspace.getState().agents.map((item) => item.id)).toEqual(["a1", "a2", "a3"]);

    expect(JSON.parse(localStorage.getItem(AGENT_ORDER_STORAGE_KEY) ?? "[]")).toEqual(["a1", "a2", "a3"]);
  });

  it("restores a saved order and puts agents added later in front", async () => {
    localStorage.setItem(AGENT_ORDER_STORAGE_KEY, JSON.stringify(["a2", "a1"]));
    mocks.agents.mockResolvedValue(
      page([
        agent("a3", "a3", "2026-12-03T00:00:00Z"),
        agent("a2", "a2", "2026-12-02T00:00:00Z"),
        agent("a1", "a1", "2026-12-01T00:00:00Z"),
      ]),
    );

    await useWorkspace.getState().load();

    expect(useWorkspace.getState().agents.map((item) => item.id)).toEqual(["a3", "a2", "a1"]);
  });

  it("ignores drags across the real and eval agent groups", () => {
    useWorkspace.setState({agents: [agent("a1")], evalAgents: [evalAgent("e1")]});

    useWorkspace.getState().moveAgent("a1", "e1", "before");

    expect(useWorkspace.getState().agents.map((item) => item.id)).toEqual(["a1"]);
    expect(useWorkspace.getState().evalAgents.map((item) => item.id)).toEqual(["e1"]);
    expect(localStorage.getItem(AGENT_ORDER_STORAGE_KEY)).toBeNull();
  });
});
