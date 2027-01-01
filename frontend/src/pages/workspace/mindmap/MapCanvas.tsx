import {Button} from "@prism/ui";
import {useEffect, useMemo, useRef, type RefObject} from "react";
import {edge, height, layout, type MapDoc, width} from "./model";

type Props = {
  folded: Set<string>;
  doc: MapDoc;
  selected: string;
  select: (id: string) => void;
  move: (id: string, target: string) => void;
  zoom: number;
  svg: RefObject<SVGSVGElement | null>;
};
export function MapCanvas({doc, selected, select, move, zoom, svg, folded}: Props) {
  const {boxes, w, h} = useMemo(() => layout(doc, folded), [doc, folded]);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef("");
  const active = boxes.find((b) => b.node.id === selected) ?? boxes[0];
  useEffect(() => {
    const el = viewport.current;
    if (!el) return;
    el.scrollLeft = (active.x + width / 2) * zoom - el.clientWidth / 2;
    el.scrollTop = (active.y + height(active) / 2) * zoom - el.clientHeight / 2;
  }, [active, zoom]);
  return (
    <div className="mm-viewport" ref={viewport}>
      <div style={{width: w * zoom, height: h * zoom, margin: "auto", position: "relative"}}>
        <div
          style={{
            width: w,
            height: h,
            transform: `scale(${zoom})`,
            transformOrigin: "top left",
            position: "absolute",
          }}
        >
          <svg ref={svg} width={w} height={h} aria-hidden="true">
            <rect width={w} height={h} fill="#f7fafc" />
            {boxes.map((b) => (
              <path
                key={b.node.id}
                d={edge(b, doc.layout)}
                fill="none"
                stroke={b.color}
                strokeOpacity=".55"
                strokeWidth="2"
              />
            ))}
            {boxes.map((b) => (
              <g key={b.node.id} transform={`translate(${b.x} ${b.y})`}>
                <rect
                  width={width}
                  height={height(b)}
                  rx="12"
                  stroke={b.color}
                  fill={b.parent ? "white" : b.color}
                />
                {b.lines.map((line, i) => (
                  <text
                    key={b.lines.slice(0, i + 1).join("")}
                    x={width / 2}
                    y={26 + i * 20}
                    fontFamily="system-ui,sans-serif"
                    fontWeight="600"
                    fontSize="14"
                    fill={b.parent ? b.color : "white"}
                    textAnchor="middle"
                  >
                    {line}
                  </text>
                ))}
              </g>
            ))}
          </svg>
          {boxes.map((b) => (
            <Button
              key={b.node.id}
              className="mm-hit"
              aria-label={b.node.text}
              aria-pressed={b === active}
              style={{left: b.x, top: b.y, width, height: height(b)}}
              onClick={() => select(b.node.id)}
              draggable={!!b.parent}
              onDragStart={(e) => {
                drag.current = b.node.id;
                e.dataTransfer.setData("text/plain", b.node.id);
              }}
              onDragEnd={() => {
                drag.current = "";
              }}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (drag.current) move(drag.current, b.node.id);
              }}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
