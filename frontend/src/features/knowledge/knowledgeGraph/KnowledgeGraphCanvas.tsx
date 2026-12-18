import "@xyflow/react/dist/style.css";
import {
  Background,
  Button,
  Controls,
  MiniMap,
  ReactFlow,
  downloadText,
  type Edge,
  type Node,
} from "@prism/ui";
import {useEffect, useMemo, useRef, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {KnowledgeGraphEdge, KnowledgeGraphNode, KnowledgeGraphView} from "../../../types";

const COMMUNITY_PALETTE = [
  "#7c3aed",
  "#2563eb",
  "#0891b2",
  "#16a34a",
  "#ca8a04",
  "#dc2626",
  "#db2777",
  "#4f46e5",
];

function communityColor(key: string) {
  let hash = 0;
  for (let index = 0; index < key.length; index += 1) {
    hash = (hash * 31 + key.charCodeAt(index)) >>> 0;
  }
  return COMMUNITY_PALETTE[hash % COMMUNITY_PALETTE.length];
}

function readStoredLayout(baseId: string): Record<string, {x: number; y: number}> {
  try {
    const raw = window.localStorage.getItem(`prism.knowledge.graph.layout.${baseId}`);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, {x?: number; y?: number}>;
    return Object.fromEntries(
      Object.entries(parsed)
        .filter(([, position]) => typeof position?.x === "number" && typeof position?.y === "number")
        .map(([key, position]) => [key, {x: position.x ?? 0, y: position.y ?? 0}]),
    );
  } catch {
    return {};
  }
}

function saveNodePosition(baseId: string, nodeId: string, position: {x: number; y: number}) {
  try {
    const stored = readStoredLayout(baseId);
    stored[nodeId] = {x: position.x, y: position.y};
    window.localStorage.setItem(`prism.knowledge.graph.layout.${baseId}`, JSON.stringify(stored));
  } catch {
    // 布局持久化失败不影响图谱展示。
  }
}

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
  focusKey,
  onError,
  onEntitySelect,
}: {
  baseId: string;
  refreshKey: string;
  focusKey?: string;
  onError: (err: unknown) => void;
  onEntitySelect?: (name: string, key: string) => void;
}) {
  const {t} = usePreferences();
  const [view, setView] = useState<KnowledgeGraphView | null>(null);
  const [loading, setLoading] = useState(true);
  const [layoutVersion, setLayoutVersion] = useState(0);
  const instanceRef = useRef<{
    fitView?: (options?: {nodes?: Array<{id: string}>; duration?: number; maxZoom?: number}) => unknown;
  } | null>(null);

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
    void layoutVersion;
    if (!view) return {nodes: [] as Node[], edges: [] as Edge[]};
    const computed = forceLayout(view.nodes, view.edges);
    const stored = readStoredLayout(baseId);
    const nodes: Node[] = view.nodes.map((node) => {
      const color = node.community_key ? communityColor(node.community_key) : "";
      return {
        id: node.id,
        position: stored[node.id] ?? computed.get(node.id) ?? {x: 0, y: 0},
        data: {label: node.name, community: node.community_title ?? ""},
        style: {
          borderRadius: 18,
          border: color ? `2px solid ${color}` : "1px solid var(--border)",
          background: color ? `color-mix(in srgb, ${color} 12%, var(--surface))` : "var(--surface)",
          color: "var(--ink)",
          fontSize: 12,
          padding: "6px 10px",
          width: "auto",
        },
      };
    });
    const edges: Edge[] = view.edges.map((edge) => ({
      id: `${edge.source}->${edge.target}`,
      source: edge.source,
      target: edge.target,
      label: edge.labels.slice(0, 2).join(" / "),
      style: {strokeWidth: Math.min(3, Math.max(1, edge.weight / 8))},
    }));
    return {nodes, edges};
  }, [view, baseId, layoutVersion]);

  const communityLegend = useMemo(() => {
    const entries = new Map<string, string>();
    for (const node of view?.nodes ?? []) {
      if (node.community_key) {
        entries.set(node.community_key, node.community_title || node.community_key);
      }
    }
    return [...entries.entries()];
  }, [view]);

  useEffect(() => {
    void flow.nodes;
    if (!focusKey || !instanceRef.current?.fitView) return;
    instanceRef.current.fitView({nodes: [{id: focusKey}], duration: 350, maxZoom: 1.4});
  }, [focusKey, flow.nodes]);

  function exportGraph() {
    if (!view) return;
    const content = JSON.stringify(
      {
        baseId,
        nodes: view.nodes,
        edges: view.edges,
        layout: readStoredLayout(baseId),
      },
      null,
      2,
    );
    downloadText(content, `knowledge-graph-${baseId}.json`, "application/json;charset=utf-8");
  }

  function resetLayout() {
    try {
      window.localStorage.removeItem(`prism.knowledge.graph.layout.${baseId}`);
    } catch {
      // 忽略浏览器存储不可用。
    }
    setLayoutVersion((value) => value + 1);
  }

  if (loading) {
    return <small className="muted">{t("正在加载图谱…")}</small>;
  }
  if (!view || view.nodes.length === 0) {
    return <small className="muted">{t("图谱还没有可显示的实体。")}</small>;
  }
  return (
    <section className="knowledge-graph-canvas" aria-label={t("知识图谱画布")}>
      <div className="knowledge-graph-canvas-toolbar">
        <Button size="small" onClick={exportGraph}>
          {t("导出 JSON")}
        </Button>
        <Button size="small" onClick={resetLayout}>
          {t("重置布局")}
        </Button>
      </div>
      {!!communityLegend.length && (
        <div className="knowledge-graph-canvas-legend">
          {communityLegend.map(([key, title]) => (
            <span key={key}>
              <i style={{background: communityColor(key)}} aria-hidden="true" />
              {title}
            </span>
          ))}
        </div>
      )}
      <ReactFlow
        nodes={flow.nodes}
        edges={flow.edges}
        fitView
        nodesConnectable={false}
        elementsSelectable
        minZoom={0.3}
        maxZoom={1.6}
        proOptions={{hideAttribution: true}}
        onInit={(instance) => {
          instanceRef.current = instance as unknown as typeof instanceRef.current;
        }}
        onNodeDragStop={(_, node) => saveNodePosition(baseId, node.id, node.position)}
        onNodeClick={(_, node) => {
          const label = String(node.data.label ?? "");
          if (label) onEntitySelect?.(label, node.id);
        }}
      >
        <Background />
        <Controls />
        <MiniMap />
      </ReactFlow>
    </section>
  );
}
