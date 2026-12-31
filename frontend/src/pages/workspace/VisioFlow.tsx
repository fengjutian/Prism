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
  const laneWidth = 336;
  const width = flow.lanes.length * laneWidth;
  const outgoing = new Map<string, DrawingFlow["edges"]>();
  for (const edge of flow.edges) {
    const list = outgoing.get(edge.from) ?? [];
    list.push(edge);
    outgoing.set(edge.from, list);
  }
  // Keep simple handoffs on one row. Reserve a full row for each branch.
  let y = 100;
  const nodes = flow.nodes.map((node, i) => {
    const prev = flow.nodes[i - 1];
    const links = prev ? outgoing.get(prev.id) : undefined;
    const handoff =
      prev &&
      node.lane === prev.lane + 1 &&
      links?.length === 1 &&
      links[0].to === node.id &&
      !outgoing.get(node.id)?.some((e) => e.to === prev.id);
    if (prev && !handoff) y += prev.kind === "decision" || node.kind === "decision" ? 119 : 90;
    const chars = Array.from(node.text.trim());
    const limit = node.kind === "decision" ? 7 : 11;
    const split = chars.length > limit ? Math.ceil(chars.length / 2) : chars.length;
    const rows = [chars.slice(0, split).join(""), chars.slice(split).join("")].filter(Boolean);
    return {...node, x: (node.lane - 0.5) * laneWidth, y, rows, half: node.kind === "decision" ? 46 : 30};
  });
  const height = y + 60;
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
          <rect
            x={laneWidth * i}
            width={laneWidth}
            height={height}
            fill="var(--accent)"
            fillOpacity={i % 2 ? ".035" : "0"}
            stroke="var(--line)"
            strokeWidth="1.4"
          />
          <rect x={laneWidth * i} width={laneWidth} height="44" fill="var(--accent)" fillOpacity=".1" />
          <text
            x={laneWidth * (i + 0.5)}
            y="28"
            textAnchor="middle"
            fontSize={Math.min(21, 300 / Math.max(1, label.length))}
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
        const back = b.y < a.y || (a.y === b.y && b.x <= a.x);
        const side = Math.sign(b.x - a.x) || 1;
        const straight = a.x === b.x && b.y > a.y && b.y - a.y <= 119;
        const mid = (a.y + b.y) / 2;
        let path: string;
        let lx = a.x + 16,
          ly = mid;
        let anchor: "start" | "middle" | "end" = "start";
        if (back) {
          // Rejections leave from the side, away from the downward approval path.
          const longReturn = Math.abs(a.lane - b.lane) > 1;
          const rail = b.x + (a.x === b.x ? -145 : -side * (longReturn ? 128 : 150));
          const exit = a.x === b.x ? -1 : side;
          path =
            a === b
              ? `M${a.x + 114} ${a.y} h30 v-52 H${a.x} V${a.y - a.half - 2}`
              : `M${a.x + exit * 114} ${a.y} H${rail} V${b.y} H${b.x + Math.sign(rail - b.x) * 116}`;
          lx = a.x + exit * 130;
          ly = a.y - 16;
          anchor = exit < 0 ? "end" : "start";
          if (longReturn) {
            const track = a.y + a.half + 15;
            path = `M${a.x + exit * 114} ${a.y} h${exit * 20} V${track} H${rail} V${b.y} H${b.x - side * 116}`;
            lx = (a.x + exit * 134 + rail) / 2;
            ly = track - 13;
            anchor = "middle";
          }
          if (a.x === b.x) {
            lx = rail + 8;
            ly = mid;
            anchor = "start";
          }
        } else if (a.y === b.y) {
          path = `M${a.x + 114} ${a.y} H${b.x - 116}`;
          lx = (a.x + b.x) / 2;
          ly = a.y - 16;
          anchor = "middle";
        } else if (straight) {
          path = `M${a.x} ${a.y + a.half} V${b.y - b.half - 2}`;
        } else if (a.x !== b.x && b.y - a.y <= 119) {
          path = `M${a.x} ${a.y + a.half} V${b.y} H${b.x - side * 116}`;
          lx = (a.x + b.x - side * 114) / 2;
          ly = b.y - 16;
          anchor = "middle";
        } else {
          const rail = b.x - side * 143;
          path = `M${a.x + side * 114} ${a.y} H${rail} V${b.y} H${b.x - side * 116}`;
          lx = (a.x + side * 114 + rail) / 2;
          ly = a.y - 16;
          anchor = "middle";
        }
        return (
          <g key={distinctKey(JSON.stringify([edge.from, edge.to, edge.label]))}>
            <path
              d={path}
              stroke="var(--accent)"
              strokeWidth="2.2"
              strokeDasharray={back ? "7 5" : undefined}
              strokeLinejoin="round"
              fill="none"
              markerEnd={`url(#${arrow})`}
            />
            {edge.label && (
              <text
                x={lx}
                y={ly}
                dominantBaseline="central"
                textAnchor={anchor}
                fontSize="17"
                fontWeight="500"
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
            <path d="M-114 0L0 -46L114 0L0 46Z" />
          ) : (
            <rect
              x="-114"
              y="-30"
              width="228"
              height="60"
              rx={n.kind === "start" || n.kind === "end" ? 30 : 8}
            />
          )}
          <text
            fill="currentColor"
            stroke="none"
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={Math.min(
              20,
              (n.kind === "decision" ? 134 : 208) / Math.max(1, Array.from(n.rows[0] ?? "").length),
            )}
          >
            {n.rows.map((row, index) => (
              <tspan key={distinctKey(row)} x="0" y={(index - (n.rows.length - 1) / 2) * 21}>
                {row}
              </tspan>
            ))}
          </text>
        </g>
      ))}
    </svg>
  );
}
