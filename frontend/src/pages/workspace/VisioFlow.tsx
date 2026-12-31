import {useId} from "react";
import type {DrawingFlow} from "./visioPreview";

export function VisioFlow({flow, zoom, name}: {flow: DrawingFlow; zoom: number; name: string}) {
  const arrow = useId();
  const counts = new Map<string, number>();
  function distinctKey(value: string) {
    const occurrence = (counts.get(value) ?? 0) + 1;
    counts.set(value, occurrence);
    return JSON.stringify([value, occurrence]);
  }
  const width = flow.lanes.length * 230,
    height = flow.nodes.length * 96 + 60;
  const nodes = flow.nodes.map((node, i) => ({...node, x: (node.lane - 0.5) * 230, y: 100 + i * 96}));
  const lookup = new Map(nodes.map((n) => [n.id, n]));
  return (
    <svg
      role="img"
      aria-label={name}
      width={`${zoom}%`}
      height={`${zoom}%`}
      viewBox={`-4 -4 ${width + 8} ${height + 8}`}
    >
      <defs>
        <marker
          id={arrow}
          viewBox="0 0 10 10"
          refX="9"
          refY="5"
          markerWidth="6"
          markerHeight="6"
          orient="auto"
        >
          <path d="M0 0L10 5L0 10Z" fill="var(--accent)" />
        </marker>
      </defs>
      {flow.lanes.map((label, i) => (
        <g key={distinctKey(label)}>
          <rect x={230 * i} width="230" height={height} fill="none" stroke="var(--border)" />
          <rect x={230 * i} width="230" height="44" fill="var(--accent)" fillOpacity=".1" />
          <text
            x={230 * i + 115}
            y="28"
            textAnchor="middle"
            fontSize={Math.min(17, 210 / Math.max(1, label.length))}
            fontWeight="600"
            fill="currentColor"
          >
            {label}
          </text>
        </g>
      ))}
      {flow.edges.map((edge) => {
        const a = lookup.get(edge.from),
          b = lookup.get(edge.to);
        if (!a || !b) return null;
        const forward = b.y > a.y;
        const direction = forward ? 1 : -1;
        const mid = a.y + direction * 48;
        const adjacent = b.y - a.y === 96;
        const gutter = b.x + (b.x > a.x ? -101 : 101);
        const path = adjacent
          ? `M${a.x} ${a.y + 28} V${mid} H${b.x} V${b.y - 29}`
          : `M${a.x} ${a.y + direction * 28} V${mid} H${gutter} V${b.y} H${b.x + Math.sign(gutter - b.x) * 81}`;
        return (
          <g key={distinctKey(JSON.stringify([edge.from, edge.to, edge.label]))}>
            <path
              d={path}
              stroke="var(--accent)"
              strokeWidth="2"
              strokeLinejoin="round"
              fill="none"
              markerEnd={`url(#${arrow})`}
            />
            {edge.label && (
              <text
                x={a.x === b.x ? a.x + 10 : (a.x + (adjacent ? b.x : gutter)) / 2}
                y={mid - 6}
                textAnchor={a.x === b.x ? "start" : "middle"}
                fontSize="14"
                fill="currentColor"
                stroke="var(--surface)"
                strokeWidth="4"
                paintOrder="stroke"
              >
                {edge.label}
              </text>
            )}
          </g>
        );
      })}
      {nodes.map((n) => (
        <g
          key={n.id}
          transform={`translate(${n.x} ${n.y})`}
          stroke="var(--accent)"
          strokeWidth="1.6"
          fill="var(--surface)"
        >
          <title>{n.text}</title>
          {n.kind === "decision" ? (
            <path d="M-80 0L0 -28L80 0L0 28Z" />
          ) : (
            <rect
              x="-80"
              y="-28"
              width="160"
              height="56"
              rx={n.kind === "start" || n.kind === "end" ? 28 : 7}
            />
          )}
          <text
            fill="currentColor"
            stroke="none"
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={Math.min(16, (n.kind === "decision" ? 110 : 146) / Math.max(1, n.text.length))}
          >
            {n.text}
          </text>
        </g>
      ))}
    </svg>
  );
}
