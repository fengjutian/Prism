import {Button, Input, Textarea} from "@prism/ui";
import {type CSSProperties, useEffect, useState} from "react";
import {fetchArtifactBlob, saveResultBlob} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {
  difference,
  openDocx,
  paintRange,
  shiftRanges,
  type ParagraphEdit,
  type WordFormat,
  type WordRange,
} from "./docxEditing";
import {WordFormatBar} from "./WordFormatBar";

type Edits = Map<number, ParagraphEdit>;
function sameFormat(a: WordFormat, b: WordFormat) {
  return (
    a.bold === b.bold &&
    a.italic === b.italic &&
    a.align === b.align &&
    a.family === b.family &&
    a.size === b.size
  );
}
type Props = {
  source: string | File;
  name: string;
  busy: boolean;
  onChange: (file?: File) => void;
  onDirty: (dirty: boolean) => void;
  onUnsaved?: (value: boolean) => void;
};

export function WordEditor({source, name, busy, onChange, onDirty, onUnsaved}: Props) {
  const {t} = usePreferences();
  const [doc, setDoc] = useState<ReturnType<typeof openDocx>>();
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState(false);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "body" | "cells" | "changed">("all");
  const [limit, setLimit] = useState(50);
  const [active, setActive] = useState(-1);
  const [draft, setDraft] = useState("");
  const [pendingFormat, setPendingFormat] = useState<WordFormat>();
  const [pendingRanges, setPendingRanges] = useState<WordRange[]>();
  const [selection, setSelection] = useState<{start: number; end: number}>();
  function resetFormatting() {
    setPendingFormat(undefined);
    setPendingRanges(undefined);
    setSelection(undefined);
  }
  const [history, setHistory] = useState<Edits[]>([new Map()]);
  const [position, setPosition] = useState(0);
  const [saved, setSaved] = useState<Edits>(history[0]);
  const edits = history[position];
  const filename = t("{0}-修改稿.docx", name.replace(/\.docx$/i, ""));
  useEffect(() => {
    let stale = false;
    async function load() {
      const blob = typeof source === "string" ? await fetchArtifactBlob(source) : source;
      if (blob.size > 32 * 1024 * 1024) throw new Error();
      const data = await blob.arrayBuffer();
      if (stale) return;
      const opened = openDocx(new Uint8Array(data));
      setDoc(opened);
      const first = opened.rows.find((r) => r.editable);
      if (first) {
        setActive(first.index);
        setDraft(first.text);
      }
    }
    void load().catch(() => {
      if (!stale) setFailed(true);
    });
    return () => {
      stale = true;
    };
  }, [source]);
  const row = doc?.rows[active];
  const original = edits.get(active)?.text ?? row?.text ?? "";
  const appliedFormat = edits.get(active)?.format ?? {};
  const format = pendingFormat ?? appliedFormat;
  const previewStyle = (style: WordFormat): CSSProperties => ({
    fontFamily: style.family,
    fontSize: style.size ? `${style.size}pt` : undefined,
    fontWeight: style.bold === undefined ? undefined : style.bold ? "bold" : "normal",
    fontStyle: style.italic === undefined ? undefined : style.italic ? "italic" : "normal",
    textAlign: style.align === "both" ? "justify" : style.align,
  });
  const appliedRanges = edits.get(active)?.ranges ?? [];
  const ranges = pendingRanges ?? appliedRanges;
  const dirty =
    original !== draft ||
    !sameFormat(format, appliedFormat) ||
    JSON.stringify(ranges) !== JSON.stringify(appliedRanges);
  const selectedStyle = selection
    ? ranges.find((r) => r.start <= selection.start && r.end >= selection.end)?.style
    : undefined;
  function updateFormat(next: WordFormat, patch?: WordFormat) {
    if (!selection) {
      setPendingFormat(next);
      if (!patch) setPendingRanges([]);
    } else if (patch && "align" in patch) {
      setPendingFormat({...format, align: patch.align});
    } else {
      setPendingRanges(paintRange(ranges, selection.start, selection.end, patch));
    }
  }
  const unsaved =
    dirty ||
    edits.size !== saved.size ||
    (edits !== saved && Array.from(edits).some(([i, value]) => saved.get(i) !== value));
  useEffect(() => {
    onUnsaved?.(unsaved);
  }, [unsaved, onUnsaved]);
  useEffect(() => {
    if (!unsaved) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);
  useEffect(() => {
    onDirty(dirty);
    return () => onDirty(false);
  }, [dirty, onDirty]);
  if (failed)
    return <p role="alert">{t("此文档无法安全编辑。请使用未加密、未保护且解压后不超过 32 MB 的 DOCX。")}</p>;
  if (!doc) return <p>{t("加载中…")}</p>;
  const rows = doc.rows.filter(
    (r) =>
      (filter === "all" ||
        (filter === "body" && !r.cell) ||
        (filter === "cells" && r.cell) ||
        (filter === "changed" && edits.has(r.index))) &&
      (!query || (edits.get(r.index)?.text ?? r.text).toLowerCase().includes(query.toLowerCase())),
  );
  const label = (r: (typeof rows)[number]) =>
    r.cell
      ? t("表 {0} · 第 {1} 行第 {2} 列 · 段 {3}", r.cell.table, r.cell.row, r.cell.column, r.cell.part)
      : t("段落 {0}", r.index + 1);
  const comparing = filter === "changed" && row && edits.has(active);
  const diff = difference(comparing ? row.text : original, draft);
  const invalid = /[\r\t]/.test(draft) || draft.split("\n").length > 1001;
  function move(stack: Edits[], index: number) {
    if (!doc) return;
    try {
      const next = stack[index];
      onChange(next.size ? doc.save(next, filename) : undefined);
      setHistory(stack);
      setPosition(index);
      setDraft(next.get(active)?.text ?? row?.text ?? "");
      resetFormatting();
      setError(false);
    } catch {
      setError(true);
    }
  }
  function apply() {
    if (!row || invalid || !dirty) return;
    const next = new Map(edits);
    if (draft === row.text && sameFormat(format, {}) && !ranges.length) next.delete(active);
    else next.set(active, {text: draft, format, ranges});
    const stack = [...history.slice(0, position + 1), next].slice(-51);
    move(stack, stack.length - 1);
  }
  return (
    <section className="ws-local">
      <div className="ws-row">
        <strong>{t("已修改 {0} 段", edits.size)}</strong>
        <div className="ws-actions">
          <Button disabled={busy || dirty || !position} onClick={() => move(history, position - 1)}>
            {t("撤销")}
          </Button>
          <Button
            disabled={busy || dirty || position === history.length - 1}
            onClick={() => move(history, position + 1)}
          >
            {t("重做")}
          </Button>
          <Button
            disabled={busy || dirty}
            type="primary"
            onClick={async () => {
              try {
                if ((await saveResultBlob(doc.save(edits, filename), filename)) !== null) setSaved(edits);
                setError(false);
              } catch {
                setError(true);
              }
            }}
          >
            {t("另存副本")}
          </Button>
        </div>
      </div>
      <small>
        {unsaved
          ? t("修改仅保存在当前页面。离开前请另存副本。")
          : t("按 Enter 分段。每次应用后可撤销，另存时写入原生 Word 段落。")}
      </small>
      <div className="ws-actions">
        {(
          [
            ["all", t("全部")],
            ["body", t("正文")],
            ["cells", t("表格")],
            ["changed", t("仅看修改")],
          ] as const
        ).map(([key, text]) => (
          <Button
            key={key}
            size="small"
            disabled={dirty}
            aria-pressed={filter === key}
            type={filter === key ? "primary" : "default"}
            onClick={() => {
              setFilter(key);
              setLimit(50);
              setQuery("");
              const first = doc.rows.find(
                (r) =>
                  r.editable &&
                  (key === "all" ||
                    (key === "body" && !r.cell) ||
                    (key === "cells" && r.cell) ||
                    (key === "changed" && edits.has(r.index))),
              );
              setActive(first?.index ?? -1);
              setDraft(first ? (edits.get(first.index)?.text ?? first.text) : "");
              resetFormatting();
            }}
          >
            {text}
          </Button>
        ))}
      </div>
      {error && <p role="alert">{t("保存失败，请重试。")}</p>}
      <div className="ws-paragraphs">
        <aside>
          <Input
            aria-label={t("搜索正文")}
            placeholder={t("搜索正文")}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setLimit(50);
            }}
          />
          {rows.slice(0, limit).map((r) => (
            <Button
              key={r.index}
              type={active === r.index ? "default" : "text"}
              aria-pressed={active === r.index}
              disabled={!r.editable || dirty || busy}
              onClick={() => {
                setActive(r.index);
                setDraft(edits.get(r.index)?.text ?? r.text);
                resetFormatting();
              }}
            >
              <span>
                <small>
                  {label(r)} {!r.editable && t("含复杂格式，已锁定")}
                </small>
                <br />
                {(edits.get(r.index)?.text ?? r.text).slice(0, 70) || t("空段落")}
              </span>
            </Button>
          ))}
          {!rows.length && t("未找到正文段落")}
          {rows.length > limit && <Button onClick={() => setLimit(limit + 50)}>{t("加载更多")}</Button>}
        </aside>
        {row && (
          <div className="ws-edit-body">
            <strong>{label(row)}</strong>
            {selection && (
              <div className="ws-row">
                <small>{t("已选中「{0}」", draft.slice(selection.start, selection.end).slice(0, 40))}</small>
                <Button size="small" onClick={() => setSelection(undefined)}>
                  {t("切换到整段")}
                </Button>
              </div>
            )}
            <WordFormatBar
              selection={!!selection}
              hasRanges={!!ranges.length}
              format={selection ? {...selectedStyle, align: format.align} : format}
              disabled={busy}
              onChange={updateFormat}
            />
            <Textarea
              style={previewStyle(format)}
              rows={7}
              value={draft}
              disabled={busy}
              aria-label={t("编辑文本")}
              maxLength={50000}
              onSelect={(e) => {
                const {selectionStart: start, selectionEnd: end} = e.currentTarget;
                setSelection(end > start ? {start, end} : undefined);
              }}
              onChange={(e) => {
                setPendingRanges(shiftRanges(ranges, draft, e.target.value));
                setSelection(undefined);
                setDraft(e.target.value);
              }}
            />
            {invalid && <small role="alert">{t("请去掉制表符，每次最多新增 1000 段。")}</small>}
            {!!ranges.length && (
              <div className="ws-diff">
                <small>{t("局部格式预览")}</small>
                <p style={{...previewStyle(format), whiteSpace: "pre-wrap"}}>
                  {ranges.map((range, i) => (
                    <span key={range.start}>
                      {draft.slice(ranges[i - 1]?.end ?? 0, range.start)}
                      <span style={previewStyle(range.style)}>{draft.slice(range.start, range.end)}</span>
                    </span>
                  ))}
                  {draft.slice(ranges[ranges.length - 1].end)}
                </p>
              </div>
            )}
            {(dirty || comparing) && (
              <div className="ws-diff" style={{whiteSpace: "pre-wrap"}}>
                <small>{t("原文")}</small>
                <p style={comparing ? undefined : previewStyle(appliedFormat)}>
                  {diff.prefix}
                  <del>{diff.removed}</del>
                  {diff.suffix}
                </p>
                <small>{t("修改后")}</small>
                <p style={previewStyle(format)}>
                  {diff.prefix}
                  <ins>{diff.added}</ins>
                  {diff.suffix}
                </p>
              </div>
            )}
            <div className="ws-actions">
              <Button
                disabled={busy || !dirty}
                onClick={() => {
                  setDraft(original);
                  resetFormatting();
                }}
              >
                {t("放弃修改")}
              </Button>
              <Button type="primary" disabled={busy || !dirty || invalid} onClick={apply}>
                {t("应用到副本")}
              </Button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
