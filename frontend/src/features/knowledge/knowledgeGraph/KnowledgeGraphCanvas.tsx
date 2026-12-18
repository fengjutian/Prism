import "@xyflow/react/dist/style.css";
import {Background, Controls, MiniMap, ReactFlow, type Edge, type Node} from "@prism/ui";
import {useEffect, useMemo, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {KnowledgeGraphEdge, KnowledgeGraphNode, KnowledgeGraphView} from "../../../types";

function forceLayout(
  nodes: KnowledgeGraphNode[],
  edges: KnowledgeGraphEdge[],
  width = 760,
  height = 420,
): Map<string, {x: number; y: number}> {
  const count = nodes.length;
  if (count === 0) return new Map();
  const positions = nodes.map((node, index) => {
    const angle = (Math.PI * 2 * index) / Math.max(1, count);
    const radius = Math.min(width, height) * 0.32;
    return {
      id: node.id,
      x: width / 2 + Math.cos(angle) * radius,
      y: height / 2 + Math.sin(angle) * radius,
      vx: 0,
      vy: 0,
    };
  });
  const indexByKey = new Map(positions.map((item, index) => [item.id, index]));
  const links = edges
    .map((edge) => [indexByKey.get(edge.source), indexByKey.get(edge.target)] as const)
    .filter((pair): pair is readonly [number, number] => pair[0] !== undefined && pair[1] !== undefined);
  const iterations = 180;
  for (let step = 0; step < iterations; step += 1) {
    const cooling = 1 - step / iterations;
    for (let left = 0; left < count; left += 1) {
      for (let right = left + 1; right < count; right += 1) {
        const a = positions[left];
        const b = positions[right];
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const squared = dx * dx + dy * dy + 0.01;
        const distance = Math.sqrt(squared);
        const force = (9000 / squared) * cooling;
        const fx = (dx / distance) * force;
        const fy = (dy / distance) * force;
        a.vx -= fx;
        a.vy -= fy;
        b.vx += fx;
        b.vy += fy;
      }
    }
    for (const [left, right] of links) {
      const a = positions[left];
      const b = positions[right];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const distance = Math.sqrt(dx * dx + dy * dy + 0.01);
      const force = (distance - 130) * 0.018 * cooling;
      const fx = (dx / distance) * force;
      const fy = (dy / distance) * force;
      a.vx += fx;
      a.vy += fy;
      b.vx -= fx;
      b.vy -= fy;
    }
    for (const item of positions) {
      item.vx += (width / 2 - item.x) * 0.0025;
      item.vy += (height / 2 - item.y) * 0.0025;
      item.vx *= 0.82;
      item.vy *= 0.82;
      item.x = Math.max(20, Math.min(width - 20, item.x + item.vx));
      item.y = Math.max(20, Math.min(height - 20, item.y + item.vy));
    }
  }
  return new Map(positions.map((item) => [item.id, {x: item.x, y: item.y}]));
}

export function KnowledgeGraphCanvas({
  baseId,
  refreshKey,
  onError,
  onEntitySelect,
}: {
  baseId: string;
  refreshKey: string;
  onError: (err: unknown) => void;
  onEntitySelect?: (name: string) => void;
}) {
  const {t} = usePreferences();
  const [view, setView] = useState<KnowledgeGraphView | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    void refreshKey;
    setLoading(true);
    api
      .knowledgeGraphView(baseId)
      .then((result) => {
        if (!cancelled) setView(result);
      })
      .catch((err) => {
        if (!cancelled) onError(err);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [baseId, refreshKey, onError]);

  const flow = useMemo(() => {
    if (!view) return {nodes: [] as Node[], edges: [] as Edge[]};
    const layout = forceLayout(view.nodes, view.edges);
    const nodes: Node[] = view.nodes.map((node) => ({
      id: node.id,
      position: layout.get(node.id) ?? {x: 0, y: 0},
      data: {label: node.name},
      style: {
        borderRadius: 18,
        border: "1px solid var(--border)",
        background: "var(--surface)",
        color: "var(--ink)",
        fontSize: 12,
        padding: "6px 10px",
        width: "auto",
      },
    }));
    const edges: Edge[] = view.edges.map((edge) => ({
      id: `${edge.source}->${edge.target}`,
      source: edge.source,
      target: edge.target,
      label: edge.labels.slice(0, 2).join(" / "),
      style: {strokeWidth: Math.min(3, Math.max(1, edge.weight / 8))},
    }));
    return {nodes, edges};
  }, [view]);

  if (loading) {
    return <small className="muted">{t("正在加载图谱…")}</small>;
  }
  if (!view || view.nodes.length === 0) {
    return <small className="muted">{t("图谱还没有可显示的实体。")}</small>;
  }
  return (
    <section className="knowledge-graph-canvas" aria-label={t("知识图谱画布")}>
      <ReactFlow
        nodes={flow.nodes}
        edges={flow.edges}
        fitView
        nodesConnectable={false}
        elementsSelectable
        minZoom={0.3}
        maxZoom={1.6}
        proOptions={{hideAttribution: true}}
        onNodeClick={(_, node) => {
          const label = String(node.data.label ?? "");
          if (label) onEntitySelect?.(label);
        }}
      >
        <Background />
        <Controls />
        <MiniMap />
      </ReactFlow>
    </section>
  );
}
