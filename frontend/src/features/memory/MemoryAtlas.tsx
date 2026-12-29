import {Button, Drawer, Input, Select, Spin, UnstyledButton} from "@prism/ui";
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
    <>
      {props.canWrite && props.scope ? (
        <Select
          label={t("画布图层")}
          value={layer}
          onChange={setLayer}
          options={[
            {value: "saved", label: t("记忆")},
            {value: "review", label: t("待审")},
          ]}
        />
      ) : (
        props.canWrite && <p className="muted">{t("选择一个 Agent 可查看待审图层。")}</p>
      )}
      <AtlasData key={layer} {...props} review={layer === "review" && props.canWrite && !!props.scope} />
    </>
  );
}

function AtlasData({agents, scope, review}: Props & {review: boolean}) {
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
        <span>{t("显示 {0} 条，已加载 {1} 条", entries.length, items.length)}</span>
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
  const [view, setView] = useState<Camera | null>(null);
  const atlas = useMemo(() => layoutAtlas(entries, size.w / size.h), [entries, size]);
  const [overview, ...groupViews] = useMemo(() => {
    return [{...atlas, x: 0, y: 0}, ...atlas.groups].map((box) => {
      const k = Math.min(1, (size.w - 24) / box.w, (size.h - 24) / box.h);
      return {k, x: size.w / 2 - (box.x + box.w / 2) * k, y: size.h / 2 - (box.y + box.h / 2) * k};
    });
  }, [atlas, size]);
  const camera = view ?? openingAtlasCamera(atlas, size) ?? overview;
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
    if (atlas.count) setView(null);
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
      <div className="atlas-bar">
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
        <span>{t("拖动空白处平移，滚轮缩放，点击卡片查看详情。")}</span>
      </div>
      <div
        className="atlas-stage"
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
          {atlas.groups.map((g, index) => (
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
                    transform: `translate(-50%,-50%) rotate(${c.tilt}deg)`,
                  }}
                  onFocus={(e) => {
                    if (e.currentTarget.matches(":focus-visible"))
                      setView({k: 1, x: size.w / 2 - g.x - c.x, y: size.h / 2 - g.y - c.y});
                  }}
                  onClick={() => select(c.record)}
                >
                  <small>{c.record.source}</small>
                  <span>{c.record.item.content}</span>
                </UnstyledButton>
              ))}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
function zoom(camera: Camera, factor: number, x: number, y: number, min: number) {
  const k = Math.max(Math.min(0.25, min), Math.min(2, camera.k * factor));
  return {k, x: x - ((x - camera.x) * k) / camera.k, y: y - ((y - camera.y) * k) / camera.k};
}
