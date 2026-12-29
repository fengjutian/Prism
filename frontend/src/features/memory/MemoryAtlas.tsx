import {CircleHelp} from "lucide-react";
import {Tooltip, Button, Drawer, Input, Select, Spin, UnstyledButton} from "@prism/ui";
import {useEffect, useMemo, useRef, useState} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent, Memory, MemoryReviewItem, MemoryDetail} from "../../types";
import {CARD, HUB, layoutAtlas, openingAtlasCamera, type AtlasEntry} from "./memoryAtlasLayout";
import "./atlas.css";

type Props = {agents: Agent[]; scope: string; canWrite: boolean};
export function MemoryAtlas(props: Props) {
  const {t} = usePreferences();
  const [layer, setLayer] = useState("saved");
  return (
    <div className="atlas-panel">
      <AtlasData key={layer} {...props} review={layer === "review" && props.canWrite && !!props.scope}>
        {props.canWrite && props.scope && (
          <Select
            label={t("画布图层")}
            value={layer}
            onChange={setLayer}
            options={[
              {value: "saved", label: t("记忆")},
              {value: "review", label: t("待审")},
            ]}
          />
        )}
      </AtlasData>
    </div>
  );
}

function AtlasData({
  agents,
  scope,
  review,
  children,
  canWrite,
}: Props & {
  review: boolean;
  children: React.ReactNode;
}) {
  const {t} = usePreferences();
  const [items, setItems] = useState<(Memory | MemoryReviewItem)[]>([]);
  const [page, setPage] = useState({offset: 0});
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [query, setQuery] = useState("");
  const [lens, setLens] = useState("");
  const [selected, select] = useState<AtlasEntry | null>(null);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setFailed(false);
    async function load() {
      try {
        if (review) {
          const data = await api.memoryReview(scope);
          if (active) setItems(data.items);
        } else {
          const data = await api.memories(undefined, 100, page.offset, scope || undefined);
          if (!active) return;
          setItems((old) =>
            Array.from(new Map([...old, ...data.items].map((row) => [row.id, row])).values()),
          );
          const next = page.offset + data.items.length;
          setNextOffset(data.items.length && next < data.total ? next : null);
        }
      } catch {
        if (active) setFailed(true);
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [page, scope, review]);
  const entries = useMemo(() => {
    const names = new Map(agents.map((a) => [a.id, a.name]));
    const needle = query.trim().toLocaleLowerCase();
    const rows: AtlasEntry[] = [];
    for (const item of items) {
      const draft = "kind" in item;
      const tag = draft ? item.subject?.trim() : item.tags.find((v) => v.trim())?.trim();
      const source = draft
        ? item.kind === "recall"
          ? t("召回冲突")
          : t("事实候选")
        : item.agent_id
          ? (names.get(item.agent_id) ?? t("Agent"))
          : t("租户");
      const name = tag || source;
      if (
        draft &&
        ((lens === "important" && item.importance !== "high") ||
          (lens === "low" && item.confidence !== "low") ||
          (lens === "conflict" && item.kind !== "recall" && item.status !== "conflict"))
      )
        continue;
      if (
        ![source, name, item.content, ...(draft ? [] : item.tags)]
          .join(" ")
          .toLocaleLowerCase()
          .includes(needle)
      )
        continue;
      rows.push({
        item,
        id: draft ? `${item.kind}:${item.id}` : item.id,
        topic: tag ? `tag:${tag}` : draft ? item.kind : `agent:${item.agent_id ?? ""}`,
        name,
        source,
      });
    }
    return rows;
  }, [agents, items, query, lens, t]);
  return (
    <>
      <div className="atlas-bar">
        <Input
          type="search"
          aria-label={t("搜索已加载的记忆")}
          placeholder={t("搜索已加载的记忆")}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {children}
        {review && (
          <Select
            label={t("筛选待审记忆")}
            value={lens}
            onChange={setLens}
            options={[
              {value: "", label: t("全部")},
              {value: "important", label: t("高重要性")},
              {value: "low", label: t("低置信度")},
              {value: "conflict", label: t("可能冲突")},
            ]}
          />
        )}
        {!loading && !failed && <span>{t("显示 {0} 条，已加载 {1} 条", entries.length, items.length)}</span>}
        <Tooltip
          title={
            <>
              {t("拖动画布或卡片，滚轮缩放，点击卡片查看详情。")}
              {canWrite && !scope && t("选择一个 Agent 可查看待审图层。")}
            </>
          }
        >
          <UnstyledButton
            className="atlas-help"
            aria-label={t("拖动画布或卡片，滚轮缩放，点击卡片查看详情。")}
          >
            <CircleHelp size={16} aria-hidden="true" />
          </UnstyledButton>
        </Tooltip>
        {loading ? (
          <Spin />
        ) : failed ? (
          <>
            <span role="alert">{t("画布加载失败")}</span>
            <Button onClick={() => setPage({...page})}>{t("重试")}</Button>
          </>
        ) : (
          !review &&
          nextOffset !== null && (
            <Button onClick={() => setPage({offset: nextOffset})}>{t("加载更多")}</Button>
          )
        )}
      </div>
      {entries.length ? (
        <Canvas entries={entries} select={select} />
      ) : (
        !loading && !failed && <p className="muted">{t("当前没有匹配的记忆卡片。")}</p>
      )}
      {selected && <Details key={selected.id} entry={selected} close={() => select(null)} />}
    </>
  );
}

function Details({entry, close}: {entry: AtlasEntry; close: () => void}) {
  const {t} = usePreferences();
  const [detail, setDetail] = useState<MemoryDetail | null>(null);
  const [failed, setFailed] = useState(false);
  const item = entry.item;
  useEffect(() => {
    if ("kind" in item) return;
    let active = true;
    api.memoryDetail(item.id).then(
      (data) => {
        if (active) setDetail(data);
      },
      () => {
        if (active) setFailed(true);
      },
    );
    return () => {
      active = false;
    };
  }, [item]);
  const data = "kind" in item ? item : detail;
  return (
    <Drawer open title={t("记忆详情")} onClose={close} width={520}>
      <strong>{entry.source}</strong>
      <p className="atlas-text">{item.content}</p>
      {"tags" in item && <p>{item.tags.join(" · ")}</p>}
      {failed ? (
        <p role="alert">{t("无法加载记忆详情")}</p>
      ) : data ? (
        <>
          <p>{t("重要性 {0} · 置信度 {1}", data.importance || "—", data.confidence || "—")}</p>
          {data.quote && <blockquote className="atlas-text">{data.quote}</blockquote>}
        </>
      ) : (
        <Spin />
      )}
    </Drawer>
  );
}

type Camera = {x: number; y: number; k: number};
function Canvas({entries, select}: {entries: AtlasEntry[]; select: (entry: AtlasEntry) => void}) {
  const {t} = usePreferences();
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({w: 800, h: 500});
  const drag = useRef<{id: number; x: number; y: number} | null>(null);
  const [motion, setMotion] = useState(() => !window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [positions, setPositions] = useState(new Map<string, {x: number; y: number}>());
  const moving = useRef<{
    pointer: number;
    startX: number;
    startY: number;
    x: number;
    y: number;
    changed: boolean;
  } | null>(null);
  const [view, setView] = useState<Camera | null>(null);
  const atlas = useMemo(() => layoutAtlas(entries, size.w / size.h), [entries, size]);
  const [overview, ...groupViews] = useMemo(() => {
    return [{...atlas, x: 0, y: 0}, ...atlas.groups].map((box) => {
      const k = Math.min(1.25, (size.w - 24) / box.w, (size.h - 24) / box.h);
      return {k, x: size.w / 2 - (box.x + box.w / 2) * k, y: size.h / 2 - (box.y + box.h / 2) * k};
    });
  }, [atlas, size]);
  const groups = useMemo(
    () =>
      atlas.groups.map((g) => ({
        ...g,
        cards: g.cards.map((card) => ({...card, ...positions.get(card.record.id)})),
      })),
    [atlas, positions],
  );
  const camera = view ?? (overview.k >= 0.82 ? overview : (openingAtlasCamera(atlas, size) ?? overview));
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => {
      const {width: w, height: h} = entry.contentRect;
      if (w > 32 && h > 32) {
        setSize({w, h});
        setView(null);
      }
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (atlas.count) {
      setView(null);
      setPositions(new Map());
    }
  }, [atlas]);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    function wheel(e: WheelEvent) {
      if (!node || e.ctrlKey) return;
      e.preventDefault();
      const rect = node.getBoundingClientRect();
      setView((old) =>
        zoom(
          old ?? camera,
          Math.exp(-e.deltaY * 0.0015),
          e.clientX - rect.left,
          e.clientY - rect.top,
          overview.k,
        ),
      );
    }
    node.addEventListener("wheel", wheel, {passive: false});
    return () => node.removeEventListener("wheel", wheel);
  }, [camera, overview.k]);
  return (
    <>
      <div className="atlas-bar atlas-controls">
        <Button onClick={() => setView(overview)}>{t("回到全景")}</Button>
        <Button
          aria-label={t("缩小画布")}
          onClick={() => setView(zoom(camera, 0.8, size.w / 2, size.h / 2, overview.k))}
        >
          −
        </Button>
        <span>{Math.round(camera.k * 100)}%</span>
        <Button
          aria-label={t("放大画布")}
          onClick={() => setView(zoom(camera, 1.25, size.w / 2, size.h / 2, overview.k))}
        >
          +
        </Button>
        <Button onClick={() => setMotion(!motion)}>{motion ? t("暂停动效") : t("播放动效")}</Button>
        <Button
          disabled={!positions.size}
          onClick={() => {
            setPositions(new Map());
            setView(overview);
          }}
        >
          {t("重置布局")}
        </Button>
      </div>
      <div
        className={motion ? "atlas-stage atlas-motion" : "atlas-stage"}
        ref={ref}
        onPointerDown={(e) => {
          if (e.button !== 0 || e.target !== e.currentTarget) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = {id: e.pointerId, x: e.clientX - camera.x, y: e.clientY - camera.y};
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (d?.id === e.pointerId) setView({...camera, x: e.clientX - d.x, y: e.clientY - d.y});
        }}
        onLostPointerCapture={() => {
          drag.current = null;
        }}
      >
        <div
          className="atlas-world"
          style={{transform: `translate(${camera.x}px,${camera.y}px) scale(${camera.k})`}}
        >
          {groups.map((g, index) => (
            <div className="atlas-group" key={g.id} style={{left: g.x, top: g.y, width: g.w, height: g.h}}>
              <svg aria-hidden="true" width={g.w} height={g.h}>
                {g.cards.map((c) => (
                  <line key={c.record.id} x1={g.hub.x} y1={g.hub.y} x2={c.x} y2={c.y} stroke="currentColor" />
                ))}
              </svg>
              <UnstyledButton
                className="atlas-hub"
                style={{left: g.hub.x, top: g.hub.y, width: HUB.w, height: HUB.h}}
                title={g.name}
                onClick={() => setView(groupViews[index])}
              >
                {g.name} · {g.cards.length}
              </UnstyledButton>
              {g.cards.map((c) => (
                <UnstyledButton
                  key={c.record.id}
                  className="atlas-note"
                  style={{
                    left: c.x,
                    top: c.y,
                    width: CARD.w,
                    height: CARD.h,
                    transform: "translate(-50%, -50%)",
                  }}
                  onFocus={(e) => {
                    if (e.currentTarget.matches(":focus-visible"))
                      setView({k: 1, x: size.w / 2 - g.x - c.x, y: size.h / 2 - g.y - c.y});
                  }}
                  onPointerDown={(e) => {
                    if (e.button !== 0 || !e.isPrimary) return;
                    e.currentTarget.setPointerCapture(e.pointerId);
                    moving.current = {
                      pointer: e.pointerId,
                      startX: e.clientX,
                      startY: e.clientY,
                      x: c.x,
                      y: c.y,
                      changed: false,
                    };
                  }}
                  onPointerMove={(e) => {
                    const start = moving.current;
                    if (
                      !start ||
                      start.pointer !== e.pointerId ||
                      !e.currentTarget.hasPointerCapture(e.pointerId)
                    )
                      return;
                    const dx = e.clientX - start.startX,
                      dy = e.clientY - start.startY;
                    if (!start.changed && Math.hypot(dx, dy) < 5) return;
                    start.changed = true;
                    const x = Math.max(CARD.w / 2, Math.min(g.w - CARD.w / 2, start.x + dx / camera.k));
                    const y = Math.max(CARD.h / 2, Math.min(g.h - CARD.h / 2, start.y + dy / camera.k));
                    setPositions((old) => new Map(old).set(c.record.id, {x, y}));
                  }}
                  onPointerCancel={() => {
                    moving.current = null;
                  }}
                  onClick={(e) => {
                    if (!moving.current?.changed || e.detail === 0) select(c.record);
                    moving.current = null;
                  }}
                >
                  <small>{c.record.source}</small>
                  <span>{c.record.item.content}</span>
                </UnstyledButton>
              ))}
            </div>
          ))}
        </div>
        {camera.k > overview.k * 1.05 && (
          <UnstyledButton
            className="atlas-mini"
            aria-label={t("在缩略图中定位")}
            onClick={(e) => {
              if (e.detail === 0) {
                setView(overview);
                return;
              }
              const matrix = e.currentTarget.querySelector("svg")?.getScreenCTM();
              if (!matrix) return;
              const point = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
              setView({k: camera.k, x: size.w / 2 - point.x * camera.k, y: size.h / 2 - point.y * camera.k});
            }}
          >
            <svg aria-hidden="true" viewBox={`0 0 ${atlas.w} ${atlas.h}`}>
              {groups.map((g) => (
                <rect
                  key={g.id}
                  x={g.x}
                  y={g.y}
                  width={g.w}
                  height={g.h}
                  rx={18}
                  fill="currentColor"
                  opacity=".25"
                />
              ))}
              <rect
                x={-camera.x / camera.k}
                y={-camera.y / camera.k}
                width={size.w / camera.k}
                height={size.h / camera.k}
                fill="currentColor"
                fillOpacity=".12"
                stroke="currentColor"
                strokeWidth={2}
                vectorEffect="non-scaling-stroke"
              />
            </svg>
          </UnstyledButton>
        )}
      </div>
    </>
  );
}
function zoom(camera: Camera, factor: number, x: number, y: number, min: number) {
  const k = Math.max(Math.min(0.25, min), Math.min(2, camera.k * factor));
  return {k, x: x - ((x - camera.x) * k) / camera.k, y: y - ((y - camera.y) * k) / camera.k};
}
