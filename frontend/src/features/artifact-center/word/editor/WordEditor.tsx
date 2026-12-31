import {Button, Input, Textarea} from "@prism/ui";
import {type CSSProperties, useEffect, useState} from "react";
import {fetchArtifactBlob, saveResultBlob} from "../../../../api";
import {usePreferences} from "../../../../preferences/Preferences";
import {
  difference,
  openDocx,
  paintRange,
  shiftRanges,
  type ParagraphEdit,
  type WordFormat,
  type WordRange,
} from "../document/docxEditing";
import {WordFormatBar} from "./WordFormatBar";
import {WordRenderer, EnginePicker} from "../preview/WordRenderer";
import type {Engine} from "../rendering/wordRendering";
import {WordObjects, Preview} from "./WordObjectPanel";
import {WordHistory, WordRewrite} from "./WordHistory";
import type {ObjectAction} from "../document/wordObjects";

type Edits = Map<number, ParagraphEdit>;
type Frame = {edits: Edits; base?: Uint8Array};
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
  expert?: string;
  scope?: string;
  source: string | File;
  name: string;
  busy: boolean;
  onChange: (file?: File) => void;
  onDirty: (dirty: boolean) => void;
  onUnsaved?: (value: boolean) => void;
  recovery?: File;
  forget?: () => void;
};

export function WordEditor({
  source,
  name,
  busy,
  onChange,
  onDirty,
  onUnsaved,
  recovery,
  forget,
  expert,
  scope,
}: Props) {
  const [paper, setPaper] = useState(false);
  const [proof, setProof] = useState<File>();
  const [engine, setEngine] = useState<Engine>("auto");
  const [oversize, setOversize] = useState(false);
  const [page, setPage] = useState(0);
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
  const [history, setHistory] = useState<Frame[]>([{edits: new Map()}]);
  const [originalDoc, setOriginalDoc] = useState<ReturnType<typeof openDocx>>();
  const [generation, setGeneration] = useState(0);
  const [position, setPosition] = useState(0);
  const [saved, setSaved] = useState<Frame>(history[0]);
  const {edits, base} = history[position];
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
      setOriginalDoc(opened);
      const first = opened.displayRows.find((r) => r.editable);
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
    base !== saved.base ||
    edits.size !== saved.edits.size ||
    (edits !== saved.edits && Array.from(edits).some(([i, value]) => saved.edits.get(i) !== value));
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
  const rows = doc.displayRows.filter(
    (r) =>
      (filter === "all" ||
        (filter === "body" && !r.cell) ||
        (filter === "cells" && r.cell) ||
        (filter === "changed" && edits.has(r.index))) &&
      (!query || (edits.get(r.index)?.text ?? r.text).toLowerCase().includes(query.toLowerCase())),
  );
  const pages: (typeof rows)[] = [[]];
  let lines = 0;
  let newPage = false;
  const images = new Map<number, typeof doc.objects.pictures>();
  if (paper)
    for (const pic of doc.objects.pictures) {
      if (!pic.position) continue;
      const index = pic.position.paragraph;
      if (!images.has(index)) images.set(index, []);
      images.get(index)?.push(pic);
    }
  type Group = {cells: (typeof rows)[]; widths: number[]};
  const groups = new Map<number, Group>();
  const followers = new Set<number>();
  if (paper)
    for (let i = 0; i < rows.length; ) {
      const r = rows[i];
      const sheet = doc.papers[r.index];
      const usable = sheet.width - sheet.left - sheet.right;
      const capacity = (sheet.height - sheet.top - sheet.bottom) / (20 * 18);
      const measure = (item: typeof r, width: number) => {
        const size = edits.get(item.index)?.format.size ?? doc.styles[item.index].size ?? 12;
        const columns = Math.max(1, Math.floor(width / (20 * size)));
        const graphic = (images.get(item.index) ?? []).reduce(
          (sum, pic) => sum + (pic.height * Math.min(1, width / pic.width)) / 360,
          0,
        );
        return (
          graphic +
          (edits.get(item.index)?.text ?? item.text)
            .split("\n")
            .reduce((n, s) => n + (Math.max(1, Math.ceil(s.length / columns)) * size) / 12, 1)
        );
      };
      let height = measure(r, usable);
      const start = i++;
      const cell = r.cell;
      if (cell && !query && filter !== "changed" && !doc.objects.tables[cell.table - 1].locked) {
        const widths = doc.objects.widths[cell.table - 1].map((n) => (n > 0 && n <= 31680 ? n : 1));
        const total = widths.reduce((a, b) => a + b, 0);
        const cells = widths.map(() => [] as typeof rows);
        while (rows[i]?.cell?.table === cell.table && rows[i].cell?.row === cell.row) i++;
        for (let n = start; n < i; n++) {
          const position = rows[n].cell;
          if (position) cells[position.column - 1].push(rows[n]);
          if (n !== start) followers.add(rows[n].index);
        }
        groups.set(r.index, {cells, widths});
        height = cells.reduce(
          (max, list, j) =>
            Math.max(
              max,
              list.reduce((sum, item) => sum + measure(item, (usable * widths[j]) / total), 0),
            ),
          0,
        );
      }
      if (lines && (newPage || doc.startsPage.has(r.index) || lines + height > capacity)) {
        pages.push([]);
        lines = 0;
      }
      for (let n = start; n < i; n++) pages[pages.length - 1].push(rows[n]);
      lines += height;
      newPage = doc.endsPage.has(r.index);
    }
  const current = Math.min(page, pages.length - 1);
  const sheet = doc.papers[pages[current][0]?.index] ?? doc.lastPaper;
  const margin = (n: number) => String((100 * n) / sheet.width) + "%";
  const paperText = (r: (typeof rows)[number]) => {
    const edit = r.index === active ? {text: draft, format, ranges} : edits.get(r.index);
    const text = edit?.text ?? r.text;
    const pics = images.get(r.index);
    if (pics?.length) {
      const area = doc.papers[r.index];
      const available = area.width - area.left - area.right;
      let cursor = 0;
      return (
        <span style={previewStyle(doc.styles[r.index])}>
          {pics.map((pic, i) => {
            const offset = pic.position?.offset ?? cursor;
            const prefix = text.slice(cursor, offset);
            cursor = offset;
            return (
              <span key={pic.path + i}>
                {prefix}
                <Preview
                  blob={pic.blob}
                  description={pic.description}
                  width={Math.min(100, (100 * pic.width) / available)}
                />
              </span>
            );
          })}
          {text.slice(cursor)}
        </span>
      );
    }
    if (!text) return t("空段落");
    const source = doc.spans[r.index];
    const original = text === r.text ? source : shiftRanges(source, r.text, text);
    const overrides = edit?.ranges ?? [];
    if (!original.length && !overrides.length)
      return <span style={previewStyle({...doc.styles[r.index], ...edit?.format})}>{text}</span>;
    const cuts = Array.from(
      new Set([
        0,
        text.length,
        ...original.flatMap((x) => [x.start, x.end]),
        ...overrides.flatMap((x) => [x.start, x.end]),
      ]),
    ).sort((a, b) => a - b);
    let i = 0,
      j = 0;
    return cuts.slice(0, -1).map((start, k) => {
      while (i < original.length && original[i].end <= start) i++;
      while (j < overrides.length && overrides[j].end <= start) j++;
      const base = original[i]?.start <= start ? original[i].style : doc.styles[r.index];
      const patch = overrides[j]?.start <= start ? overrides[j].style : {};
      return (
        <span key={start} style={previewStyle({...base, ...edit?.format, ...patch})}>
          {text.slice(start, cuts[k + 1])}
        </span>
      );
    });
  };
  function turnPage(to: number) {
    const first = pages[to]?.find((r) => r.editable);
    setPage(to);
    setActive(first?.index ?? -1);
    setDraft(first ? (edits.get(first.index)?.text ?? first.text) : "");
    resetFormatting();
  }
  const label = (r: (typeof rows)[number]) =>
    r.cell
      ? t("表 {0} · 第 {1} 行第 {2} 列 · 段 {3}", r.cell.table, r.cell.row, r.cell.column, r.cell.part)
      : t("段落 {0}", r.index + 1);
  const comparing = filter === "changed" && row && edits.has(active);
  const diff = difference(comparing ? row.text : original, draft);
  const invalid = draft.length > 50000 || /[\r\t]/.test(draft) || draft.split("\n").length > 1001;
  const inline = paper && pages[current].some((r) => r.index === active);
  const textEditor = (
    <Textarea
      style={{
        ...previewStyle({...doc.styles[active], ...format}),
        ...(inline ? ({width: "100%", lineHeight: 1.5, resize: "vertical"} as const) : {}),
      }}
      rows={
        inline
          ? Math.min(
              34,
              draft.split("\n").reduce((n, s) => n + Math.max(1, Math.ceil(s.length / 28)), 1),
            )
          : 7
      }
      value={draft}
      disabled={busy}
      aria-label={t("编辑文本")}
      maxLength={50000}
      onMouseUp={(e) => {
        const {selectionStart: start, selectionEnd: end} = e.currentTarget;
        setSelection(end > start ? {start, end} : undefined);
      }}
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
  );
  const renderRow = (r: (typeof rows)[number], grouped = false) =>
    inline && active === r.index ? (
      <div key={r.index}>{textEditor}</div>
    ) : (
      <Button
        key={r.index}
        type={active === r.index ? "default" : "text"}
        aria-pressed={active === r.index}
        aria-label={grouped ? label(r) : undefined}
        disabled={!r.editable || dirty || busy}
        onClick={() => {
          setActive(r.index);
          setDraft(edits.get(r.index)?.text ?? r.text);
          resetFormatting();
        }}
      >
        <span
          style={
            paper
              ? {
                  ...previewStyle({align: doc.styles[r.index].align, ...edits.get(r.index)?.format}),
                  display: "block",
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                  width: "100%",
                }
              : undefined
          }
        >
          {(!paper || (r.cell && !grouped)) && (
            <>
              <small>
                {label(r)} {!r.editable && t("含复杂格式，已锁定")}
              </small>
              <br />
            </>
          )}
          {paper ? paperText(r) : (edits.get(r.index)?.text ?? r.text).slice(0, 70) || t("空段落")}
        </span>
      </Button>
    );
  function move(stack: Frame[], index: number) {
    if (!doc || !originalDoc) return;
    try {
      const {edits: next, base: bytes} = stack[index];
      const target = bytes === base ? doc : bytes ? openDocx(bytes) : originalDoc;
      onChange(next.size || bytes ? target.save(next, filename) : undefined);
      setHistory(stack);
      setPosition(index);
      const selected = target === doc ? active : (target.displayRows.find((r) => r.editable)?.index ?? -1);
      if (target !== doc) {
        setDoc(target);
        setActive(selected);
        setPage(0);
        setFilter("all");
        setLimit(50);
        setQuery("");
      }
      setGeneration((g) => g + 1);
      setDraft(next.get(selected)?.text ?? target.rows[selected]?.text ?? "");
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
    const stack = [...history.slice(0, position + 1), {edits: next, base}].slice(-51);
    move(stack, stack.length - 1);
  }
  function structural(action: ObjectAction | Uint8Array) {
    if (!doc || dirty || busy) return;
    try {
      const bytes = action instanceof Uint8Array ? action : doc.pack(edits, action);
      const stack: Frame[] = [...history.slice(0, position + 1), {base: bytes, edits: new Map()}].slice(-51);
      const seen = new Set<Uint8Array>();
      let total = 0;
      for (let i = stack.length - 1; i >= 0; i--) {
        const data = stack[i].base;
        if (data && !seen.has(data)) {
          total += data.byteLength;
          seen.add(data);
        }
        if (total > 64 * 1024 * 1024) {
          stack.splice(0, i + 1);
          break;
        }
      }
      move(stack, stack.length - 1);
    } catch {
      setError(true);
    }
  }
  return (
    <section className="ws-local">
      <div className="ws-actions ws-engine">
        <Button
          type="primary"
          disabled={busy || invalid}
          onClick={() => {
            if (proof) {
              setProof(undefined);
              return;
            }
            try {
              const changes = new Map(edits);
              if (dirty && row) changes.set(active, {text: draft, format, ranges});
              const copy = doc.save(changes, filename);
              setOversize(copy.size > 16 * 1024 * 1024);
              if (copy.size <= 16 * 1024 * 1024) setProof(copy);
            } catch {
              setError(true);
            }
          }}
        >
          {proof ? t("返回文档编辑") : t("按实际排版预览")}
        </Button>
        {!proof && <EnginePicker engine={engine} change={setEngine} />}
      </div>
      {oversize && <small role="alert">{t("副本超过 16 MB，无法在线渲染。")}</small>}
      {proof ? (
        <WordRenderer draft={proof} engine={engine} />
      ) : (
        <>
          {recovery && position === 0 && (
            <div className="word-studio-row">
              <span>{t("发现本次登录期间保留的修改稿。")}</span>
              <Button
                disabled={dirty || busy}
                onClick={async () => {
                  try {
                    structural(new Uint8Array(await recovery.arrayBuffer()));
                  } catch {
                    setError(true);
                  }
                }}
              >
                {t("恢复修改稿")}
              </Button>
              <Button disabled={busy} onClick={forget}>
                {t("忽略草稿")}
              </Button>
            </div>
          )}
          <div className="ws-document-tools">
            <div className="word-studio-row">
              <strong>{base ? t("已更新文档副本") : t("已修改 {0} 段", edits.size)}</strong>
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
                      if ((await saveResultBlob(doc.save(edits, filename), filename)) !== null)
                        setSaved(history[position]);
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
            <WordObjects key={generation} objects={doc.objects} busy={busy || dirty} apply={structural} />
            <WordHistory
              key={JSON.stringify([scope, generation])}
              scope={scope}
              busy={busy || dirty}
              pack={() => doc.pack(edits)}
              restore={structural}
            />
          </div>
          <div className="ws-actions ws-view-options">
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
                    setPage(0);
                    setLimit(50);
                    setQuery("");
                    const first = doc.displayRows.find(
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
            <div className="ws-actions">
              <Button
                aria-pressed={paper}
                onClick={() => {
                  setPaper(!paper);
                  setPage(0);
                }}
              >
                {paper ? t("返回段落列表") : t("模拟纸张编辑")}
              </Button>
              {paper && (
                <>
                  <Button disabled={!current || dirty || busy} onClick={() => turnPage(current - 1)}>
                    {t("上一页")}
                  </Button>
                  <small>{t("估算分页 {0} / {1} · 点击段落编辑", current + 1, pages.length)}</small>
                  <Button
                    disabled={current >= pages.length - 1 || dirty || busy}
                    onClick={() => turnPage(current + 1)}
                  >
                    {t("下一页")}
                  </Button>
                </>
              )}
            </div>
          </div>
          <div className={paper ? "ws-paragraphs ws-paper" : "ws-paragraphs"}>
            <aside
              style={
                paper
                  ? {
                      aspectRatio: sheet.width + "/" + sheet.height,
                      padding: [sheet.top, sheet.right, sheet.bottom, sheet.left].map(margin).join(" "),
                    }
                  : undefined
              }
            >
              <Input
                aria-label={t("搜索正文")}
                placeholder={t("搜索正文")}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setPage(0);
                  setLimit(50);
                }}
              />
              {(paper ? pages[current] : rows.slice(0, limit)).map((r) => {
                if (followers.has(r.index)) return null;
                const group = groups.get(r.index);
                if (!group) return renderRow(r);
                return (
                  <div
                    key={r.index}
                    style={{
                      display: "grid",
                      gridTemplateColumns: group.widths.map((n) => "minmax(0," + n + "fr)").join(" "),
                      minWidth: 0,
                    }}
                  >
                    {group.cells.map((cell, i) => (
                      <div
                        key={i}
                        style={{border: "1px solid var(--border)", minWidth: 0, overflowWrap: "anywhere"}}
                      >
                        {cell.map((p) => renderRow(p, true))}
                      </div>
                    ))}
                  </div>
                );
              })}
              {!rows.length && t("未找到正文段落")}
              {!paper && rows.length > limit && (
                <Button onClick={() => setLimit(limit + 50)}>{t("加载更多")}</Button>
              )}
            </aside>
            {row && (
              <div className="ws-edit-body">
                <strong>{label(row)}</strong>
                {selection && (
                  <div className="word-studio-row">
                    <small>
                      {t("已选中「{0}」", draft.slice(selection.start, selection.end).slice(0, 40))}
                    </small>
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
                {!inline && textEditor}
                {invalid && (
                  <small role="alert">
                    {draft.length > 50000
                      ? t("单次编辑最多 50000 个字符。")
                      : t("请去掉制表符，每次最多新增 1000 段。")}
                  </small>
                )}
                <div className="ws-actions ws-apply">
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
                {expert && (
                  <WordRewrite
                    key={JSON.stringify([generation, active, draft, selection])}
                    expert={expert}
                    busy={busy}
                    text={selection ? draft.slice(selection.start, selection.end) : draft}
                    apply={(value) => {
                      const next = selection
                        ? draft.slice(0, selection.start) + value + draft.slice(selection.end)
                        : value;
                      setPendingRanges(shiftRanges(ranges, draft, next));
                      setSelection(undefined);
                      setDraft(next);
                    }}
                  />
                )}
                {(!!ranges.length || !!doc.spans[active]?.length) && (
                  <div className="ws-diff">
                    <small>{t("局部格式预览")}</small>
                    <p
                      style={{
                        ...previewStyle({align: doc.styles[active]?.align, ...format}),
                        whiteSpace: "pre-wrap",
                      }}
                    >
                      {paperText(row)}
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
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}
