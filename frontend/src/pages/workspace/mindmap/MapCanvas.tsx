import {Button} from "@prism/ui";
import {usePreferences} from "../../../preferences/Preferences";
import {useEffect, useMemo, useRef, type RefObject} from "react";
import {edge, height, layout, type MapDoc, width} from "./model";

type Props = {
  command: (id: string, key: string) => void;
  context: (id: string, x: number, y: number) => void;
  setZoom: (number: number) => void;
  folded: Set<string>;
  doc: MapDoc;
  selected: string;
  select: (id: string) => void;
  move: (id: string, target: string) => void;
  zoom: number;
  svg: RefObject<SVGSVGElement | null>;
};
export function MapCanvas({
  doc,
  selected,
  select,
  move,
  zoom,
  svg,
  folded,
  command,
  context,
  setZoom,
}: Props) {
  const {t} = usePreferences();
  const {boxes, w, h} = useMemo(() => layout(doc, folded), [doc, folded]);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef("");
  const pan = useRef<{x: number; y: number} | undefined>(undefined);
  useEffect(() => {
    const el = viewport.current;
    if (!el) return;
    function wheel(e: WheelEvent) {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      setZoom(Math.max(0.1, Math.min(2, zoom * Math.exp(-e.deltaY / 500))));
    }
    el.addEventListener("wheel", wheel, {passive: false});
    return () => el.removeEventListener("wheel", wheel);
  }, [zoom, setZoom]);
  const active = boxes.find((b) => b.node.id === selected) ?? boxes[0];
  useEffect(() => {
    const el = viewport.current;
    if (!el) return;
    el.scrollLeft = (active.x + width / 2) * zoom - el.clientWidth / 2;
    el.scrollTop = (active.y + height(active) / 2) * zoom - el.clientHeight / 2;
  }, [active, zoom]);
  return (
    <div className="mm-surface">
      <div
        className="mm-viewport"
        ref={viewport}
        onPointerDown={(e) => {
          if (e.button !== 0 || e.pointerType !== "mouse" || (e.target as Element).closest(".mm-hit")) return;
          const el = e.currentTarget;
          el.setPointerCapture(e.pointerId);
          pan.current = {x: el.scrollLeft + e.clientX, y: el.scrollTop + e.clientY};
        }}
        onPointerMove={(e) => {
          if (!pan.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
          e.currentTarget.scrollLeft = pan.current.x - e.clientX;
          e.currentTarget.scrollTop = pan.current.y - e.clientY;
        }}
        onLostPointerCapture={() => {
          pan.current = undefined;
        }}
      >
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
            <MapDiagram svg={svg} diagram={{boxes, w, h}} doc={doc} />
            {boxes.map((b) => (
              <Button
                key={b.node.id}
                className="mm-hit"
                aria-label={b.node.text}
                aria-pressed={b === active}
                style={{left: b.x, top: b.y, width, height: height(b)}}
                onClick={() => select(b.node.id)}
                onContextMenu={(e) => {
                  e.preventDefault();
                  context(b.node.id, e.clientX, e.clientY);
                }}
                onDoubleClick={() => command(b.node.id, "F2")}
                onKeyDown={(e) => {
                  if (
                    !e.shiftKey &&
                    !e.altKey &&
                    !e.ctrlKey &&
                    !e.metaKey &&
                    ["Enter", "Tab", "Delete", "F2"].includes(e.key)
                  ) {
                    e.preventDefault();
                    command(b.node.id, e.key);
                  }
                }}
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
      <div className="mm-overview">
        {boxes.length > 2 && (
          <Button
            className="mm-mini"
            aria-label={t("小地图定位")}
            onClick={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              const x = ((e.clientX - r.left) / r.width) * w,
                y = ((e.clientY - r.top) / r.height) * h;
              const distance = (b: typeof active) =>
                Math.hypot((b.x + width / 2 - x) / w, (b.y + height(b) / 2 - y) / h);
              select(boxes.reduce((a, b) => (distance(a) < distance(b) ? a : b)).node.id);
            }}
          >
            <svg
              width="132"
              height="76"
              viewBox={`0 0 ${w} ${h}`}
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              {boxes.map((b) => (
                <rect
                  key={b.node.id}
                  x={b.x}
                  y={b.y}
                  width={width}
                  height={height(b)}
                  rx="8"
                  fill={b === active ? "#f97316" : b.color}
                />
              ))}
            </svg>
          </Button>
        )}
        <Button
          size="small"
          onClick={() => {
            const el = viewport.current;
            if (el) setZoom(Math.min(1, el.clientWidth / w, el.clientHeight / h));
          }}
        >
          {t("适应画布")}
        </Button>
      </div>
    </div>
  );
}

function MapDiagram({
  doc,
  diagram,
  svg,
}: {
  doc: MapDoc;
  diagram: ReturnType<typeof layout>;
  svg?: RefObject<SVGSVGElement | null>;
}) {
  const {boxes, w, h} = diagram;
  return (
    <svg ref={svg} width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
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
          {b.node.sources?.length || b.node.contributors?.length ? (
            <g transform={`translate(${width - 5} 4)`}>
              <circle r="10" fill={b.node.sources?.length ? "#0369a1" : "#7e22ce"} stroke="#fff" />
              <text y="4" fill="white" fontSize="11" textAnchor="middle">
                {b.node.sources?.length ? "↗" : "✦"}
              </text>
            </g>
          ) : null}
        </g>
      ))}
    </svg>
  );
}

export function MapPreview({doc}: {doc: MapDoc}) {
  const {t} = usePreferences();
  const diagram = useMemo(() => layout(doc, new Set()), [doc]);
  return (
    <div className="mm-visual">
      <strong>{t("预览 · {0} 个节点", diagram.boxes.length)}</strong>
      <div>
        <MapDiagram diagram={diagram} doc={doc} />
      </div>
    </div>
  );
}
