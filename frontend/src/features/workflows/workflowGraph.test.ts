import {describe, it, expect} from "vitest";
import {
  specToGraph,
  graphToSpec,
  defaultSpecFor,
  nextNodeId,
  localGraphIssues,
  DEFAULT_PORT,
  PORT_TRUE,
  PORT_FALSE,
  type CanvasGraph,
} from "./workflowGraph";

describe("specToGraph", () => {
  it("读节点 kind 与配置", () => {
    const graph = specToGraph({
      name: "demo",
      nodes: [
        {id: "draft", kind: "agent", agent: "writer", prompt: "写一段"},
        {id: "gate", kind: "branch", when: "{{draft.text}} != ''"},
      ],
      edges: [{from: "draft", to: "gate"}],
    });
    expect(graph.nodes).toHaveLength(2);
    expect(graph.nodes[0].data.kind).toBe("agent");
    expect(graph.nodes[0].data.spec.agent).toBe("writer");
    expect(graph.nodes[0].data.spec.prompt).toBe("写一段");
    expect(graph.nodes[1].data.kind).toBe("branch");
  });

  it("保留节点位置", () => {
    const graph = specToGraph({
      nodes: [{id: "a", kind: "noop", position: {x: 120, y: 40}}],
      edges: [],
    });
    expect(graph.nodes[0].position).toEqual({x: 120, y: 40});
  });

  it("没有 position 时用原点，不报错", () => {
    const graph = specToGraph({nodes: [{id: "a", kind: "noop"}], edges: []});
    expect(graph.nodes[0].position).toEqual({x: 0, y: 0});
  });

  it("普通边的端口是 out", () => {
    const graph = specToGraph({
      nodes: [
        {id: "a", kind: "noop"},
        {id: "b", kind: "noop"},
      ],
      edges: [{from: "a", to: "b"}],
    });
    expect(graph.edges[0].sourceHandle).toBe(DEFAULT_PORT);
    expect(graph.edges[0].branchPort).toBeUndefined();
  });

  it("分支的 true/false 边带端口", () => {
    const graph = specToGraph({
      nodes: [
        {id: "g", kind: "branch"},
        {id: "y", kind: "noop"},
        {id: "n", kind: "noop"},
      ],
      edges: [
        {from: "g", to: "y", port: "true"},
        {from: "g", to: "n", port: "false"},
      ],
    });
    expect(graph.edges.map((edge) => edge.sourceHandle)).toEqual([PORT_TRUE, PORT_FALSE]);
    expect(graph.edges[0].branchPort).toBe(PORT_TRUE);
  });

  it("展开 next 糖成边", () => {
    const graph = specToGraph({
      nodes: [
        {id: "a", kind: "noop", next: "b"},
        {id: "b", kind: "noop"},
      ],
      edges: [],
    });
    expect(graph.edges).toHaveLength(1);
    expect(graph.edges[0].source).toBe("a");
    expect(graph.edges[0].target).toBe("b");
  });

  it("展开 then/else 糖成带端口的边", () => {
    const graph = specToGraph({
      nodes: [
        {id: "g", kind: "branch", then: ["y"], else: ["n"]},
        {id: "y", kind: "noop"},
        {id: "n", kind: "noop"},
      ],
      edges: [],
    });
    const ports = graph.edges.map((edge) => edge.sourceHandle).sort();
    expect(ports).toEqual([PORT_FALSE, PORT_TRUE]);
  });

  it("糖与显式边指向同一处时不产生重复边", () => {
    const graph = specToGraph({
      nodes: [
        {id: "a", kind: "noop", next: "b"},
        {id: "b", kind: "noop"},
      ],
      edges: [{from: "a", to: "b"}],
    });
    expect(graph.edges).toHaveLength(1);
  });

  it("忽略没有 id 的节点，不抛异常", () => {
    const graph = specToGraph({nodes: [{kind: "noop"}, {id: "ok", kind: "noop"}], edges: []});
    expect(graph.nodes.map((node) => node.id)).toEqual(["ok"]);
  });

  it("空 spec 得到空图", () => {
    const graph = specToGraph({});
    expect(graph.nodes).toHaveLength(0);
    expect(graph.edges).toHaveLength(0);
  });
});

describe("graphToSpec", () => {
  it("普通出边还原成 next 糖", () => {
    const graph: CanvasGraph = {
      nodes: [
        {id: "a", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
        {id: "b", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
      ],
      edges: [{id: "e1", source: "a", target: "b", sourceHandle: DEFAULT_PORT, targetHandle: "in"}],
    };
    const spec = graphToSpec(graph, "demo");
    const nodes = spec.nodes as Record<string, unknown>[];
    expect(nodes[0].next).toBe("b");
    expect(nodes[1].next).toBeUndefined();
  });

  it("分支出边还原成 then/else 糖", () => {
    const graph: CanvasGraph = {
      nodes: [
        {id: "g", type: "workflow", position: {x: 0, y: 0}, data: {kind: "branch", spec: {when: "1 > 0"}}},
        {id: "y", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
        {id: "n", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
      ],
      edges: [
        {
          id: "e1",
          source: "g",
          target: "y",
          sourceHandle: PORT_TRUE,
          targetHandle: "in",
          branchPort: PORT_TRUE,
        },
        {
          id: "e2",
          source: "g",
          target: "n",
          sourceHandle: PORT_FALSE,
          targetHandle: "in",
          branchPort: PORT_FALSE,
        },
      ],
    };
    const spec = graphToSpec(graph, "demo");
    const g = (spec.nodes as Record<string, unknown>[])[0];
    expect(g.then).toBe("y");
    expect(g.else).toBe("n");
    expect(g.next).toBeUndefined();
  });

  it("同一源节点的多个出边写成 id 列表", () => {
    const graph: CanvasGraph = {
      nodes: [
        {id: "a", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
        {id: "b", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
        {id: "c", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
      ],
      edges: [
        {id: "e1", source: "a", target: "b", sourceHandle: DEFAULT_PORT, targetHandle: "in"},
        {id: "e2", source: "a", target: "c", sourceHandle: DEFAULT_PORT, targetHandle: "in"},
      ],
    };
    const spec = graphToSpec(graph, "demo");
    expect((spec.nodes as Record<string, unknown>[])[0].next).toEqual(["b", "c"]);
  });

  it("位置写回 spec", () => {
    const graph: CanvasGraph = {
      nodes: [{id: "a", type: "workflow", position: {x: 33, y: 44}, data: {kind: "noop", spec: {}}}],
      edges: [],
    };
    const spec = graphToSpec(graph, "demo");
    expect((spec.nodes as Record<string, unknown>[])[0].position).toEqual({x: 33, y: 44});
  });

  it("output 为空时不写 output 字段", () => {
    const graph: CanvasGraph = {
      nodes: [{id: "a", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}}],
      edges: [],
    };
    expect(graphToSpec(graph, "demo", {}).output).toBeUndefined();
    expect(graphToSpec(graph, "demo", {body: "x"}).output).toEqual({body: "x"});
  });

  it("分支上误连的普通端口被忽略（后端会拒，写进去只会更糟）", () => {
    const graph: CanvasGraph = {
      nodes: [
        {id: "g", type: "workflow", position: {x: 0, y: 0}, data: {kind: "branch", spec: {}}},
        {id: "x", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
      ],
      edges: [{id: "e1", source: "g", target: "x", sourceHandle: DEFAULT_PORT, targetHandle: "in"}],
    };
    const spec = graphToSpec(graph, "demo");
    const g = (spec.nodes as Record<string, unknown>[])[0];
    expect(g.next).toBeUndefined();
    expect(g.then).toBeUndefined();
  });
});

describe("往返转换", () => {
  it("spec → 图 → spec 保持语义不变", () => {
    const original = {
      name: "往返",
      nodes: [
        {id: "draft", kind: "agent", agent: "writer", prompt: "写"},
        {id: "gate", kind: "branch", when: "{{draft.text}} != ''"},
        {id: "yes", kind: "noop"},
        {id: "no", kind: "noop"},
        {id: "done", kind: "approval", ask: "发布？"},
      ],
      edges: [
        {from: "draft", to: "gate"},
        {from: "gate", to: "yes", port: "true"},
        {from: "gate", to: "no", port: "false"},
        {from: "yes", to: "done"},
        {from: "no", to: "done"},
      ],
      output: {body: "{{draft.text}}"},
    };
    const graph = specToGraph(original);
    const back = graphToSpec(graph, "往返", original.output);
    const nodes = back.nodes as Record<string, unknown>[];

    const find = (id: string) => nodes.find((node) => node.id === id)!;
    expect(find("draft").kind).toBe("agent");
    expect(find("draft").agent).toBe("writer");
    expect(find("gate").then).toBe("yes");
    expect(find("gate").else).toBe("no");
    expect(find("draft").next).toBe("gate");
    expect(find("yes").next).toBe("done");
    expect(back.output).toEqual({body: "{{draft.text}}"});
  });

  it("往返两次结果稳定（幂等）", () => {
    const original = {
      nodes: [
        {id: "a", kind: "agent", agent: "w", prompt: "p"},
        {id: "b", kind: "noop"},
      ],
      edges: [{from: "a", to: "b"}],
    };
    const once = graphToSpec(specToGraph(original), "x");
    const twice = graphToSpec(specToGraph(once), "x");
    expect(twice).toEqual(once);
  });
});

describe("defaultSpecFor", () => {
  it("每种 kind 都给出非空默认配置", () => {
    expect(defaultSpecFor("agent").agent).toBeTruthy();
    expect(defaultSpecFor("tool").tool).toBeTruthy();
    expect(defaultSpecFor("branch").when).toBeTruthy();
    expect(defaultSpecFor("loop").step).toBeTruthy();
    expect(defaultSpecFor("approval").ask).toBeTruthy();
    expect(defaultSpecFor("script").code).toBeTruthy();
    expect(defaultSpecFor("http").url).toBeTruthy();
    expect(defaultSpecFor("form").fields).toBeTruthy();
    expect(defaultSpecFor("delay").seconds as number).toBeGreaterThan(0);
    expect(defaultSpecFor("subflow").workflow).toBeTruthy();
    expect(defaultSpecFor("noop")).toEqual({});
  });

  it("给了真实 Agent 名就用它做兜底", () => {
    expect(defaultSpecFor("agent", "我的 Agent").agent).toBe("我的 Agent");
    expect(defaultSpecFor("loop", "我的 Agent").step).toMatchObject({agent: "我的 Agent"});
  });

  it("没有可用 Agent 时退回占位符（不返回空，避免后端报「缺少 agent」）", () => {
    expect(defaultSpecFor("agent").agent).toBe("writer");
    expect(defaultSpecFor("agent", "").agent).toBe("writer");
  });
});

describe("nextNodeId", () => {
  it("跳过已占用的 id", () => {
    expect(nextNodeId("agent", ["agent1"])).toBe("agent2");
    expect(nextNodeId("agent", ["agent1", "agent2"])).toBe("agent3");
  });

  it("空图时从 1 开始", () => {
    expect(nextNodeId("tool", [])).toBe("tool1");
  });
});

describe("localGraphIssues", () => {
  it("检出自环", () => {
    const graph: CanvasGraph = {
      nodes: [{id: "a", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}}],
      edges: [{id: "e", source: "a", target: "a", sourceHandle: DEFAULT_PORT, targetHandle: "in"}],
    };
    expect(localGraphIssues(graph).some((issue) => issue.includes("连到了自己"))).toBe(true);
  });

  it("检出没有出边的分支", () => {
    const graph: CanvasGraph = {
      nodes: [{id: "g", type: "workflow", position: {x: 0, y: 0}, data: {kind: "branch", spec: {}}}],
      edges: [],
    };
    expect(localGraphIssues(graph).some((issue) => issue.includes("没有条件出边"))).toBe(true);
  });

  it("合法图没有问题", () => {
    const graph: CanvasGraph = {
      nodes: [
        {id: "g", type: "workflow", position: {x: 0, y: 0}, data: {kind: "branch", spec: {}}},
        {id: "y", type: "workflow", position: {x: 0, y: 0}, data: {kind: "noop", spec: {}}},
      ],
      edges: [
        {
          id: "e",
          source: "g",
          target: "y",
          sourceHandle: PORT_TRUE,
          targetHandle: "in",
          branchPort: PORT_TRUE,
        },
      ],
    };
    expect(localGraphIssues(graph)).toEqual([]);
  });
});
