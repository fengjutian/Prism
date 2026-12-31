import {ExcelAccess} from "./ExcelAccess";
import {sheetCalculator} from "./sheetCalculation";
import {columnLabel, coordinate} from "./sheetCoordinates";
import {pasteChanges, copyRange, pasteLimit} from "./sheetClipboard";
import {OfficeExport} from "../../../desktop/OfficeExport";
import {Button, Empty, FilePicker, Textarea, Modal, Input, Pagination, UnstyledButton} from "@prism/ui";
import {Download, FilePlus2, FileSpreadsheet, LayoutTemplate, SearchX, Send} from "lucide-react";
import {RecentFilesTable} from "../RecentFilesTable";
import "../word/wordStudio.css";
import {useState, useEffect, useRef, useMemo, memo, useCallback} from "react";
import {useNavigate, useLocation, useParams} from "react-router-dom";
import {artifactFilename} from "@shared/media/artifactMedia";
import {api, saveResultBlob, fetchArtifactBlob, downloadArtifact} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useWorkspace} from "../../../stores/workspace";
import {useUi} from "../../../stores/ui";
import {useChat} from "../../../stores/chat";
import type {Artifact} from "../../../types";
import {AssistantTools, TemplateCenter, bounds, type Selection} from "./ExcelTools";
import {workbookPreview} from "./workbookPreview";
import {validateChange, editWorkbook, type CellChange} from "./workbookEdit";
import "./excelStudio.css";
import {lazy, Suspense} from "react";
const GridStudio = lazy(() => import("./GridStudio"));

// Undo states share the source buffer and only retain the edits.
type Revision = {changes: CellChange[]; source: Uint8Array};

function Preview({
  file,
  revision,
  onRevise,
  selection,
  select,
  editing,
  setEditing,
  busy,
}: {
  file: File;
  revision?: Revision;
  editing?: CellChange;
  setEditing: (value?: CellChange) => void;
  onRevise: (next?: Revision) => void;
  selection?: Selection;
  select: (value?: Selection) => void;
  busy: boolean;
}) {
  const [offset, setOffset] = useState({row: 0, col: 0});
  const [target, setTarget] = useState("");
  const [paste, setPaste] = useState<CellChange[]>();
  const [invalid, setInvalid] = useState(false);
  const bytes = useRef<Uint8Array | null>(null);
  const {t} = usePreferences();
  const [sheets, setSheets] = useState<ReturnType<typeof workbookPreview>>();
  const [failed, setFailed] = useState(false);
  const [index, setIndex] = useState(0);
  useEffect(() => {
    let live = true;
    setFailed(false);
    setSheets(undefined);
    setIndex(0);
    setOffset({row: 0, col: 0});
    setTarget("");
    setPaste(undefined);
    if (file.size > 12 * 1024 * 1024) {
      setFailed(true);
      return;
    }
    void file
      .arrayBuffer()
      .then((data) => {
        if (live) {
          bytes.current = new Uint8Array(data);
          setSheets(workbookPreview(bytes.current));
        }
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
    };
  }, [file]);
  const grid = useMemo(() => {
    try {
      return sheets?.[index]?.read();
    } catch {
      return undefined;
    }
  }, [sheets, index]);
  const [showResults, setShowResults] = useState(false);
  const {language} = usePreferences();
  const numberFormat = useMemo(
    () => new Intl.NumberFormat(language, {maximumSignificantDigits: 12}),
    [language],
  );
  const path = sheets?.[index]?.path ?? "";
  const changes = revision?.changes;
  const current = useMemo(
    () =>
      new Map(
        (changes ?? []).filter((change) => change.path === path).map((change) => [change.address, change]),
      ),
    [changes, path],
  );
  const rowsPerPage = 30;
  const colsPerPage = 16;
  const stats = useMemo(
    () => (grid && selection ? sheetCalculator(grid, current)(bounds(selection)) : undefined),
    [selection, grid, current],
  );
  const results = useMemo(() => {
    const values = new Map<string, string>();
    if (!showResults || !grid) return values;
    const calculate = sheetCalculator(grid, current);
    for (const row of grid.values.slice(offset.row, offset.row + rowsPerPage)) {
      for (let col = offset.col; col < Math.min(grid.width, offset.col + colsPerPage); col++) {
        if (row.kinds[col] !== "formula") continue;
        const n = Number(row.number);
        const result = calculate({left: col, right: col, top: n, bottom: n});
        if (result.ok) values.set(columnLabel(col) + row.number, numberFormat.format(result.sum));
      }
    }
    return values;
  }, [showResults, grid, current, offset, numberFormat]);
  if (failed) return <p>{t("文件过大或格式不支持预览，请确认工作簿可正常打开。")}</p>;
  if (!sheets) return <p>{t("加载中…")}</p>;
  if (!grid) return <p>{t("无法预览工作表")}</p>;
  const visibleRows = grid.values.slice(offset.row, offset.row + rowsPerPage);
  const cols = Array.from({length: Math.min(colsPerPage, grid.width - offset.col)}, (_, i) =>
    columnLabel(offset.col + i),
  );
  const showPage = (row: number, col: number) => {
    select();
    setOffset({row, col});
    setTarget("");
  };
  function goTo() {
    if (!grid || !sheets) return;
    try {
      const address = target.trim().toUpperCase();
      const pos = coordinate(address);
      const idx = grid.byRow.get(pos.row)?.index ?? -1;
      if (idx < 0 || pos.col >= grid.width) throw new Error();
      setOffset({
        row: Math.floor(idx / rowsPerPage) * rowsPerPage,
        col: Math.floor(pos.col / colsPerPage) * colsPerPage,
      });
      select({sheet: sheets[index].name, anchor: address, end: address});
      setTarget("");
      requestAnimationFrame(() =>
        document
          .querySelector<HTMLElement>(".xs-grid [data-active=true]")
          ?.scrollIntoView?.({block: "nearest", inline: "nearest"}),
      );
    } catch {
      useUi.getState().setError(t("请输入当前工作表内有效的单元格地址。"));
    }
  }
  function apply(batch?: CellChange[]) {
    const updates = batch ?? (editing ? [editing] : []);
    if (!updates.length || !bytes.current || !grid) return;
    const touched = new Set(updates.map((change) => change.address));
    const next = (changes ?? []).filter((change) => change.path !== path || !touched.has(change.address));
    const originals = grid.byRow;
    for (const update of updates) {
      const {row, col} = coordinate(update.address);
      const original = originals.get(row);
      if (
        (original?.cells[col] ?? "") !== update.value ||
        (update.value !== "" && update.numeric !== (original?.formats[col] === "number"))
      )
        next.push(update);
    }
    try {
      for (const update of updates) validateChange(update);
      onRevise(next.length ? {changes: next, source: bytes.current} : undefined);
      setEditing(undefined);
      setPaste(undefined);
    } catch {
      if (batch) {
        setPaste(undefined);
        useUi.getState().setError(t("粘贴失败，工作簿未更改。"));
      } else setInvalid(true);
    }
  }
  const area = selection && bounds(selection);
  const active = selection?.end;
  const selectedRow = active
    ? visibleRows.find((row) => row.number === String(coordinate(active).row))
    : undefined;
  const column = active ? coordinate(active).col : 0;
  const selectedValue = active ? (current.get(active)?.value ?? selectedRow?.cells[column] ?? "") : "";
  const editable = active && selectedRow && !selectedRow.locked && selectedRow.formats[column] !== "locked";
  function startEdit(address: string, value: string, numeric: boolean) {
    setInvalid(false);
    setEditing({path, address, value, numeric});
  }

  return (
    <>
      <div className="xs-actions">
        {sheets.map((sheet, i) => (
          <Button
            key={sheet.name}
            size="small"
            aria-pressed={i === index}
            type={i === index ? "primary" : "default"}
            disabled={!!editing}
            onClick={() => {
              showPage(0, 0);
              setIndex(i);
            }}
          >
            {sheet.name}
          </Button>
        ))}
      </div>
      <div className="xs-actions">
        {grid.values.length > rowsPerPage && (
          <>
            <Button
              size="small"
              disabled={!!editing || !offset.row}
              onClick={() => showPage(offset.row - rowsPerPage, offset.col)}
            >
              {t("上一页")}
            </Button>
            <small>
              {t(
                "第 {0} / {1} 页",
                offset.row / rowsPerPage + 1,
                Math.ceil(grid.values.length / rowsPerPage),
              )}
            </small>
            <Button
              size="small"
              disabled={!!editing || offset.row + rowsPerPage >= grid.values.length}
              onClick={() => showPage(offset.row + rowsPerPage, offset.col)}
            >
              {t("下一页")}
            </Button>
          </>
        )}
        {grid.width > colsPerPage && (
          <>
            <Button
              size="small"
              disabled={!!editing || !offset.col}
              onClick={() => showPage(offset.row, offset.col - colsPerPage)}
            >
              {t("前一组列")}
            </Button>
            <small>
              {cols[0]}–{cols.at(-1)}
            </small>
            <Button
              size="small"
              disabled={!!editing || offset.col + colsPerPage >= grid.width}
              onClick={() => showPage(offset.row, offset.col + colsPerPage)}
            >
              {t("后一组列")}
            </Button>
          </>
        )}
        <div style={{width: 120}}>
          <Input
            aria-label={t("单元格地址")}
            placeholder="AA31"
            disabled={!!editing}
            value={target}
            onChange={(e) => setTarget(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") goTo();
            }}
          />
        </div>
        <Button size="small" disabled={!target.trim() || !!editing} onClick={goTo}>
          {t("定位")}
        </Button>
      </div>
      <small>
        {t(
          "已载入 {0} 行，最右列 {1}。试算仅供预览，不写入工作簿。",
          grid.values.length,
          columnLabel(grid.width - 1),
        )}
      </small>
      {paste && (
        <Modal
          open
          title={t("确认批量粘贴")}
          okText={t("应用到副本")}
          cancelText={t("取消")}
          onCancel={() => setPaste(undefined)}
          onOk={() => apply(paste)}
        >
          <p>
            {t(
              "将覆盖 {0} 至 {1} 的 {2} 个单元格，空白值会清空原内容。公式按文本粘贴。",
              paste[0].address,
              paste[paste.length - 1].address,
              paste.length,
            )}
          </p>
        </Modal>
      )}
      <small>
        {grid.locked
          ? t("包含保护、合并单元格或数组公式的工作表仅供预览。")
          : t("按住 Shift 扩选，双击编辑。Ctrl+C 复制，Ctrl+V 批量粘贴。公式只读。")}
      </small>
      <div className="xs-actions">
        <Button
          size="small"
          type={showResults ? "primary" : "default"}
          aria-pressed={showResults}
          onClick={() => setShowResults(!showResults)}
        >
          {t("显示试算值")}
        </Button>
        {showResults && (
          <small>{t("支持同表四则运算及 SUM、AVERAGE、MIN、MAX、COUNT。无法试算时显示公式原文。")}</small>
        )}
      </div>
      <div className="xs-formula">
        <code>{area?.range ?? "—"}</code>
        <i>fx</i>
        {!editing && (
          <>
            <Input readOnly aria-label={t("单元格值或公式")} value={selectedValue} />
            <Button
              size="small"
              disabled={!editable || busy}
              onClick={() => {
                if (active && editable)
                  startEdit(
                    active,
                    selectedValue,
                    current.get(active)?.numeric ?? selectedRow?.formats[column] === "number",
                  );
              }}
            >
              {t("编辑选中单元格")}
            </Button>
          </>
        )}
        {editing && (
          <>
            <Input
              autoFocus
              aria-label={t("单元格内容")}
              value={editing.value}
              onKeyDown={(event) => {
                if (event.nativeEvent.isComposing) return;
                if (event.key === "Enter") apply();
                if (event.key === "Escape") setEditing(undefined);
              }}
              onChange={(e) => {
                setInvalid(false);
                setEditing({...editing, value: e.target.value});
              }}
            />
            <Button type="primary" size="small" onClick={() => apply()}>
              {t("应用到副本")}
            </Button>
          </>
        )}
      </div>
      {editing && (
        <>
          <div className="xs-actions">
            {[false, true].map((numeric) => (
              <Button
                key={String(numeric)}
                type={numeric === editing.numeric ? "primary" : "default"}
                aria-pressed={numeric === editing.numeric}
                onClick={() => setEditing({...editing, numeric})}
              >
                {numeric ? t("数值") : t("文本")}
              </Button>
            ))}
          </div>
          <Button size="small" onClick={() => setEditing(undefined)}>
            {t("取消")}
          </Button>
          {invalid && <p role="alert">{t("无法修改，请检查数据类型、内容或工作簿大小。")}</p>}
        </>
      )}
      {stats && area && (
        <div className="xs-stats" role="status">
          {stats.ok ? (
            area.left === area.right && area.top === area.bottom ? (
              selectedRow?.kinds[column] === "formula" ? (
                <strong>{t("公式试算值 {0}", numberFormat.format(stats.sum))}</strong>
              ) : (
                <span>{t("已选中 {0}", area.range)}</span>
              )
            ) : (
              <>
                <span>{t("非空 {0}", stats.filled)}</span>
                <span>{t("数值 {0}", stats.count)}</span>
                {stats.average !== null && stats.min !== null && stats.max !== null && (
                  <>
                    <strong>{t("合计 {0}", numberFormat.format(stats.sum))}</strong>
                    <span>{t("平均值 {0}", numberFormat.format(stats.average))}</span>
                    <span>{t("最小值 {0}", numberFormat.format(stats.min))}</span>
                    <span>{t("最大值 {0}", numberFormat.format(stats.max))}</span>
                  </>
                )}
              </>
            )
          ) : (
            <span>
              {stats.problem === "cycle"
                ? t("检测到循环引用，无法试算。")
                : stats.problem === "zero"
                  ? t("除数为零，无法试算。")
                  : stats.problem === "limit"
                    ? t("计算范围或引用层数超出试算限制。")
                    : stats.problem === "error"
                      ? t("选区或引用的单元格存在数值错误。")
                      : t("包含暂不支持的公式或引用，请在 Excel 中重算。")}
            </span>
          )}
        </div>
      )}
      <div className="xs-scroll" key={`${path}:${offset.row}:${offset.col}`}>
        <div
          className="xs-grid"
          style={{gridTemplateColumns: `44px repeat(${cols.length}, minmax(112px,1fr))`}}
        >
          <strong />
          {cols.map((c) => (
            <strong key={c}>{c}</strong>
          ))}
          {visibleRows.map((row) => (
            <div key={row.number} style={{display: "contents"}}>
              <strong>{row.number}</strong>
              {cols.map((c, i) => {
                const col = offset.col + i;
                const address = c + row.number;
                const change = current.get(address);
                const value = change?.value ?? row.cells[col] ?? "";
                const locked = row.locked || row.formats[col] === "locked";
                const highlighted =
                  area &&
                  Number(row.number) >= area.top &&
                  Number(row.number) <= area.bottom &&
                  col >= area.left &&
                  col <= area.right;
                const choose = (extend: boolean) =>
                  select({
                    sheet: sheets[index].name,
                    anchor: extend && selection ? selection.anchor : address,
                    end: address,
                  });
                return (
                  <UnstyledButton
                    key={c}
                    disabled={!!editing || busy}
                    className="xs-cell"
                    data-edited={!!change}
                    data-selected={!!highlighted}
                    data-active={address === active}
                    data-calculated={results.has(address)}
                    aria-pressed={!!highlighted}
                    title={value}
                    aria-label={t("选中 {0}，当前值为 {1}", address, results.get(address) ?? value)}
                    onCopy={(event) => {
                      if (!area || !highlighted) return;
                      event.preventDefault();
                      try {
                        event.clipboardData.setData("text/plain", copyRange(grid, area, current));
                      } catch {
                        useUi.getState().setError(t("一次最多复制 10000 个单元格。"));
                      }
                    }}
                    onPaste={(event) => {
                      event.preventDefault();
                      if (busy || editing || paste) return;
                      try {
                        const start = area && highlighted ? columnLabel(area.left) + area.top : address;
                        setPaste(
                          pasteChanges(event.clipboardData.getData("text/plain"), grid, path, start, current),
                        );
                      } catch {
                        useUi
                          .getState()
                          .setError(
                            t(
                              "请粘贴不超过 {0} 个单元格的矩形数据，目标必须在表内连续可编辑，且不含公式。",
                              pasteLimit,
                            ),
                          );
                      }
                    }}
                    onClick={(event) => choose(event.shiftKey)}
                    onDoubleClick={() => {
                      choose(false);
                      if (!locked)
                        startEdit(address, value, change?.numeric ?? row.formats[col] === "number");
                    }}
                    onKeyDown={(event) => {
                      if (event.key === "F2" && !locked) {
                        event.preventDefault();
                        choose(false);
                        startEdit(address, value, change?.numeric ?? row.formats[col] === "number");
                        return;
                      }
                      const step =
                        event.key === "ArrowRight"
                          ? 1
                          : event.key === "ArrowLeft"
                            ? -1
                            : event.key === "ArrowUp"
                              ? -cols.length
                              : event.key === "ArrowDown"
                                ? cols.length
                                : 0;
                      if (!step) return;
                      event.preventDefault();
                      if (
                        (event.key === "ArrowRight" && i === cols.length - 1) ||
                        (event.key === "ArrowLeft" && i === 0)
                      )
                        return;
                      const buttons = Array.from(
                        event.currentTarget.closest(".xs-grid")?.querySelectorAll<HTMLElement>(".xs-cell") ??
                          [],
                      );
                      const next = buttons[buttons.indexOf(event.currentTarget) + step];
                      if (next) {
                        next.focus();
                        next.dispatchEvent(
                          new MouseEvent("click", {bubbles: true, shiftKey: event.shiftKey}),
                        );
                      }
                    }}
                  >
                    {results.get(address) ?? value}
                  </UnstyledButton>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

const WorkbookPreview = memo(Preview);

export default function ExcelStudio() {
  const {workbookId} = useParams();
  const {state} = useLocation();
  const {t, language} = usePreferences();
  const navigate = useNavigate();
  const [draft, setDraft] = useState<string>(state?.excelPrompt ?? "");
  const [file, setFile] = useState<File>();
  const [editing, setEditing] = useState<CellChange>();
  const [selection, select] = useState<Selection>();
  const [revision, setRevision] = useState<Revision>();
  const [undo, setUndo] = useState<(Revision | undefined)[]>([]);
  const [redo, setRedo] = useState<(Revision | undefined)[]>([]);
  const revise = useCallback(
    (next?: Revision) => {
      setUndo((previous) => [...previous.slice(-4), revision]);
      setRedo([]);
      setRevision(next);
    },
    [revision],
  );

  const [discard, setDiscard] = useState<"restore" | "remove">();
  const [saved, setSaved] = useState<Revision>();
  const dirty = revision && revision !== saved;
  const output = useRef<{revision: Revision; copy: File} | undefined>(undefined);
  function exportCopy(original: File, version: Revision) {
    if (output.current?.revision === version) return output.current.copy;
    const copy = new File(
      [editWorkbook(version.source, version.changes)],
      original.name.replace(/\.xlsx$/i, "-edited.xlsx"),
      {type: original.type},
    );
    output.current = {revision: version, copy};
    return copy;
  }
  async function saveCopy(original: File, version: Revision) {
    setBusy(true);
    try {
      const copy = exportCopy(original, version);
      if ((await saveResultBlob(copy, copy.name)) !== null && mounted.current) setSaved(version);
    } catch (e) {
      handle(e);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function removeFile() {
    setDiscard(undefined);
    setRevision(undefined);
    setEditing(undefined);
    select(undefined);
    setUndo([]);
    setRedo([]);
    output.current = undefined;
    setSaved(undefined);
    setFile(undefined);
    navigate("/office/excel", {state: {excelPrompt: draft}});
  }
  const [books, setBooks] = useState<Artifact[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const [dialog, setDialog] = useState<"templates" | "create" | null>(null);
  const [busy, setBusy] = useState(false);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState(false);
  const mounted = useRef(false);
  const loading = useWorkspace((s) => s.loading);
  const expert = useWorkspace((s) => s.agents.find((a) => ["Excel 专家", "Excel Expert"].includes(a.name)));
  const handle = useUi((s) => s.handle);
  useEffect(() => {
    mounted.current = true;
    setRevision(undefined);
    let live = true;
    setEditing(undefined);
    select(undefined);
    setUndo([]);
    setRedo([]);
    output.current = undefined;
    setSaved(undefined);
    setFile(undefined);
    setError(false);
    setReading(Boolean(workbookId));
    if (workbookId) {
      void api
        .artifact(workbookId)
        .then(async (item) => {
          if (item.id !== workbookId || !/\.xlsx$/i.test(item.path)) throw new Error();
          const blob = await fetchArtifactBlob(item.id);
          if (live)
            setFile(
              new File([blob], artifactFilename(item.path), {
                type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              }),
            );
        })
        .catch(() => {
          if (live) setError(true);
        })
        .finally(() => {
          if (live) setReading(false);
        });
    } else {
      setStatus("loading");
    }
    return () => {
      live = false;
      mounted.current = false;
    };
  }, [workbookId]);
  useEffect(() => {
    if (workbookId || status !== "loading") return;
    let live = true;
    void api
      .artifacts({offset: 0, limit: 100})
      .then((result) => {
        if (!live) return;
        setBooks(result.items.filter((a) => /\.xlsx$/i.test(a.path)));
        setStatus("ready");
      })
      .catch(() => {
        if (live) setStatus("error");
      });
    return () => {
      live = false;
    };
  }, [workbookId, status]);
  const [advanced, setAdvanced] = useState<{source?: File}>();
  async function submit(extra?: File, instruction = draft) {
    if (busy || loading || reading || error || !instruction.trim() || (workbookId && !file)) return;
    setBusy(true);
    try {
      const attachment = extra ?? (file && revision ? exportCopy(file, revision) : file);
      let agent = expert;
      if (!agent) {
        agent = (await api.instantiateAgentTemplate("excel-expert", {locale: language})).agent;
        if (!mounted.current) return;
        useWorkspace.getState().upsert(agent);
      }
      const conversation = await api.createConversation(agent.id, "craft");
      if (!mounted.current) return;
      useWorkspace.getState().addToDock(agent.id);
      useWorkspace.getState().setActive(agent.id);
      await useChat.getState().load(agent.id, conversation);
      if (!mounted.current) return;
      const chat = useChat.getState();
      if (chat.conversation?.id !== conversation.id || useWorkspace.getState().activeAgentId !== agent.id) {
        useUi.getState().setError(t("当前对话已变更，请重新发起任务。"));
        return;
      }
      const focus =
        !extra && selection
          ? t("优先处理工作表「{0}」中的 {1} 区域。", selection.sheet, bounds(selection).range)
          : "";
      chat.setInput(
        attachment
          ? [t("请先阅读附件，再按以下要求处理。保留原件。"), focus, instruction].filter(Boolean).join("\n\n")
          : instruction,
      );
      const sent = chat.send(attachment ? [attachment] : []);
      navigate("/chat");
      if (!(await sent) && !useUi.getState().error && !useChat.getState().interruptedReply)
        useUi.getState().setError(t("未能启动任务，请重试。"));
    } catch (e) {
      handle(e);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  const home = !workbookId && !file;
  const composer = (
    <div className="xs-expert">
      <h3>{t("Excel 专家")}</h3>
      {expert?.tool_scope && <ExcelAccess key={expert.id} agent={expert} />}
      {file && (
        <AssistantTools
          selection={selection}
          clear={() => {
            if (!editing) select(undefined);
          }}
          append={(value) => setDraft((existing) => [existing.trim(), value].filter(Boolean).join("\n\n"))}
        />
      )}
      {!home && <TemplateCenter choose={setDraft} />}
      <strong>{t("制表要求")}</strong>
      <Textarea
        rows={8}
        aria-label={t("制表要求")}
        placeholder={t("描述数据来源、计算规则和希望生成的报表。")}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
      />
      {!home && <small>{t("发送后将新建对话，并附上所选工作簿。")}</small>}
      <Button
        type="primary"
        disabled={!!editing || loading || busy || reading || error || !draft.trim()}
        icon={<Send size={16} />}
        onClick={() => void submit()}
      >
        {t("发送给 Excel 专家")}
      </Button>
    </div>
  );
  const picker = (
    <FilePicker
      accept=".xlsx"
      onFiles={(files) => {
        const next = files[0];
        if (!next) return;
        if (!/\.xlsx$/i.test(next.name)) {
          useUi.getState().setError(t("请选择 .xlsx 工作簿"));
          return;
        }
        setFile(next);
      }}
    >
      {t("打开本地工作簿")}
    </FilePicker>
  );
  if (advanced)
    return (
      <Suspense fallback={t("正在加载表格编辑器…")}>
        <GridStudio
          source={advanced.source}
          busy={busy || loading}
          agentId={expert?.id}
          send={submit}
          close={() => setAdvanced(undefined)}
        />
      </Suspense>
    );
  if (home) {
    const matches = books.filter((book) =>
      artifactFilename(book.path).toLowerCase().includes(query.trim().toLowerCase()),
    );
    const current = Math.min(page, Math.ceil(matches.length / size) || 1);
    return (
      <div className="workspace-page word-studio ws-home">
        <section className="ws-box ws-recent" aria-busy={status === "loading"}>
          <div className="word-studio-row">
            <h2>{t("最近的工作簿")}</h2>
            <div className="ws-actions">
              <Input
                aria-label={t("按文件名搜索")}
                placeholder={t("按文件名搜索")}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setPage(1);
                }}
              />
              <Button onClick={() => setAdvanced({})}>{t("新建空白工作簿")}</Button>
              {picker}
              <Button icon={<LayoutTemplate size={16} />} onClick={() => setDialog("templates")}>
                {t("模板中心")}
              </Button>
              <Button type="primary" icon={<FilePlus2 size={16} />} onClick={() => setDialog("create")}>
                {t("新建工作簿")}
              </Button>
            </div>
          </div>
          {status === "loading" ? (
            t("加载中…")
          ) : status === "error" ? (
            <div role="alert">
              {t("加载工作簿列表失败")} <Button onClick={() => setStatus("loading")}>{t("重试")}</Button>
            </div>
          ) : !matches.length ? (
            <div className="xs-workbooks-empty" role="status">
              <Empty
                image={
                  query.trim() ? (
                    <SearchX size={42} strokeWidth={1.4} />
                  ) : (
                    <FileSpreadsheet size={42} strokeWidth={1.4} />
                  )
                }
                description={query.trim() ? t("未找到匹配的工作簿") : t("暂无工作簿")}
              />
            </div>
          ) : (
            <>
              <RecentFilesTable
                files={matches.slice((current - 1) * size, current * size)}
                icon={FileSpreadsheet}
                actions={(book) => (
                  <>
                    <Button
                      type="text"
                      onClick={() =>
                        navigate(`/office/excel/${encodeURIComponent(book.id)}`, {
                          state: {excelPrompt: draft},
                        })
                      }
                    >
                      {t("打开")}
                    </Button>
                    <Button
                      type="text"
                      title={t("下载 {0}", artifactFilename(book.path))}
                      aria-label={t("下载 {0}", artifactFilename(book.path))}
                      icon={<Download size={16} aria-hidden />}
                      onClick={() =>
                        void downloadArtifact(book.id, artifactFilename(book.path)).catch(handle)
                      }
                    />
                  </>
                )}
              />
              <Pagination
                current={current}
                pageSize={size}
                total={matches.length}
                showTotal={(n) => t("共 {0} 条", n)}
                onChange={(next, limit) => {
                  setPage(next);
                  setSize(limit);
                }}
              />
            </>
          )}
        </section>
        {dialog && (
          <Modal
            open
            title={dialog === "templates" ? t("模板中心") : t("新建工作簿")}
            width={680}
            footer={null}
            onCancel={() => {
              if (!busy) setDialog(null);
            }}
          >
            {dialog === "templates" ? (
              <div className="xs-template-dialog">
                <TemplateCenter
                  choose={(prompt) => {
                    setDraft(prompt);
                    setDialog("create");
                  }}
                />
              </div>
            ) : (
              composer
            )}
          </Modal>
        )}
      </div>
    );
  }
  return (
    <div className="xs-studio">
      <section>
        <div className="xs-actions xs-heading">
          <h2>
            <FileSpreadsheet size={22} />
            {t("Excel 工作台")}
          </h2>
          {file && (
            <Button
              disabled={busy || !!editing}
              onClick={() => {
                try {
                  setAdvanced({source: revision ? exportCopy(file, revision) : file});
                } catch (e) {
                  handle(e);
                }
              }}
            >
              {t("专业编辑")}
            </Button>
          )}
          {(workbookId || file) && (
            <Button
              disabled={busy || !!editing}
              onClick={() => {
                if (dirty) setDiscard("remove");
                else removeFile();
              }}
            >
              {t("移除工作簿")}
            </Button>
          )}
          {file && <OfficeExport file={file} name={file.name} />}
          {workbookId && file && (
            <Button onClick={() => void downloadArtifact(workbookId, file.name).catch(handle)}>
              {t("下载原稿")}
            </Button>
          )}
        </div>
        {reading ? (
          <p>{t("加载中…")}</p>
        ) : error ? (
          <p role="alert">{t("工作簿加载失败，请检查文件或权限。")}</p>
        ) : file ? (
          <>
            <h3>{file.name}</h3>
            {revision && (
              <div className="xs-actions">
                <strong>{t("已修改 {0} 个单元格，发送时使用副本。", revision.changes.length)}</strong>
                <Button
                  type="primary"
                  disabled={busy || !!editing}
                  onClick={() => void saveCopy(file, revision)}
                >
                  {t("另存 Excel 副本")}
                </Button>
                <Button
                  disabled={busy || !!editing}
                  onClick={() => (dirty ? setDiscard("restore") : revise(undefined))}
                >
                  {t("恢复原稿")}
                </Button>
              </div>
            )}
            {discard && (
              <Modal
                open
                title={t("放弃未保存的修改？")}
                okText={t("放弃修改")}
                cancelText={t("取消")}
                onCancel={() => setDiscard(undefined)}
                onOk={() => {
                  if (discard === "remove") removeFile();
                  else {
                    setDiscard(undefined);
                    revise(undefined);
                  }
                }}
              >
                {t("当前修改尚未另存。继续后将丢失本页的修改。")}
              </Modal>
            )}
            {(undo.length > 0 || redo.length > 0) && (
              <div className="xs-actions">
                <Button
                  size="small"
                  disabled={!!editing || busy || !undo.length}
                  onClick={() => {
                    setRedo([...redo, revision]);
                    setRevision(undo.at(-1));
                    setUndo(undo.slice(0, -1));
                  }}
                >
                  {t("撤销修改")}
                </Button>
                <Button
                  size="small"
                  disabled={!!editing || busy || !redo.length}
                  onClick={() => {
                    setUndo([...undo, revision]);
                    setRevision(redo.at(-1));
                    setRedo(redo.slice(0, -1));
                  }}
                >
                  {t("重做修改")}
                </Button>
              </div>
            )}
            <WorkbookPreview
              file={file}
              revision={revision}
              onRevise={revise}
              busy={busy}
              selection={selection}
              select={select}
              editing={editing}
              setEditing={setEditing}
            />
          </>
        ) : null}
      </section>
      <section>{composer}</section>
    </div>
  );
}
