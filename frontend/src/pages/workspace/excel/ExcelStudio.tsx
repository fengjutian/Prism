import {OfficeExport} from "../../../desktop/OfficeExport";
import {Button, FilePicker, Textarea, Modal, Input, UnstyledButton} from "@prism/ui";
import {FileSpreadsheet, Upload, Send} from "lucide-react";
import {useState, useEffect, useRef, useMemo} from "react";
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
import {editWorkbook, type CellChange} from "./workbookEdit";
import "./excelStudio.css";

type Revision = {changes: CellChange[]; copy: File};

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
  if (failed) return <p>{t("文件过大或格式不支持预览，请确认工作簿可正常打开。")}</p>;
  if (!sheets) return <p>{t("加载中…")}</p>;
  if (!grid) return <p>{t("无法预览工作表")}</p>;
  const path = sheets[index].path;
  const changes = revision?.changes ?? [];
  const current = new Map(
    changes.filter((change) => change.path === path).map((change) => [change.address, change]),
  );
  function apply() {
    if (!editing || !bytes.current) return;
    const next = changes.filter(
      (change) => change.path !== editing.path || change.address !== editing.address,
    );
    const original = grid?.values.find((row) => row.number === editing.address.slice(1));
    const col = editing.address.charCodeAt(0) - 65;
    if (
      (original?.cells[col] ?? "") !== editing.value ||
      (editing.value !== "" && editing.numeric !== (original?.formats[col] === "number"))
    )
      next.push(editing);
    try {
      const copy = next.length
        ? new File([editWorkbook(bytes.current, next)], file.name.replace(/\.xlsx$/i, "-edited.xlsx"), {
            type: file.type,
          })
        : undefined;
      onRevise(copy ? {changes: next, copy} : undefined);
      setEditing(undefined);
    } catch {
      setInvalid(true);
    }
  }
  const area = selection && bounds(selection);
  const active = selection?.end;
  const selectedRow = grid.values.find((row) => row.number === active?.slice(1));
  const column = active ? active.charCodeAt(0) - 65 : 0;
  const selectedValue = active ? (current.get(active)?.value ?? selectedRow?.cells[column] ?? "") : "";
  const editable = active && selectedRow && !selectedRow.locked && selectedRow.formats[column] !== "locked";
  function startEdit(address: string, value: string, numeric: boolean) {
    setInvalid(false);
    setEditing({path, address, value, numeric});
  }
  const cols = Array.from({length: grid.width}, (_, i) => String.fromCharCode(65 + i));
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
              select();
              setIndex(i);
            }}
          >
            {sheet.name}
          </Button>
        ))}
      </div>
      <small>{t("预览前 30 行及 A–P 列，显示原始值或公式，不重算。")}</small>
      <small>
        {grid.locked
          ? t("包含保护、合并单元格或数组公式的工作表仅供预览。")
          : t("单击选中，按住 Shift 再单击可扩选。双击编辑，公式只读。")}
      </small>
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
            <Button type="primary" size="small" onClick={apply}>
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
      <div className="xs-scroll">
        <div
          className="xs-grid"
          style={{gridTemplateColumns: `44px repeat(${grid.width}, minmax(112px,1fr))`}}
        >
          <strong />
          {cols.map((c) => (
            <strong key={c}>{c}</strong>
          ))}
          {grid.values.map((row) => (
            <div key={row.number} style={{display: "contents"}}>
              <strong>{row.number}</strong>
              {cols.map((c, i) => {
                const address = c + row.number;
                const change = current.get(address);
                const value = change?.value ?? row.cells[i] ?? "";
                const locked = row.locked || row.formats[i] === "locked";
                const highlighted =
                  area &&
                  Number(row.number) >= area.top &&
                  Number(row.number) <= area.bottom &&
                  c.charCodeAt(0) >= area.left &&
                  c.charCodeAt(0) <= area.right;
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
                    aria-pressed={!!highlighted}
                    title={value}
                    aria-label={t("选中 {0}，当前值为 {1}", address, value)}
                    onClick={(event) => choose(event.shiftKey)}
                    onDoubleClick={() => {
                      choose(false);
                      if (!locked) startEdit(address, value, change?.numeric ?? row.formats[i] === "number");
                    }}
                    onKeyDown={(event) => {
                      if (event.key === "F2" && !locked) {
                        event.preventDefault();
                        choose(false);
                        startEdit(address, value, change?.numeric ?? row.formats[i] === "number");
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
                    {value}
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
  function revise(next?: Revision) {
    setUndo([...undo.slice(-4), revision]);
    setRedo([]);
    setRevision(next);
  }

  const [discard, setDiscard] = useState<"restore" | "remove">();
  const [saved, setSaved] = useState<File>();
  const dirty = revision && revision.copy !== saved;
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const attachment = revision?.copy ?? file;
  function removeFile() {
    setDiscard(undefined);
    setRevision(undefined);
    setEditing(undefined);
    select(undefined);
    setUndo([]);
    setRedo([]);
    setFile(undefined);
    navigate("/office/excel", {state: {excelPrompt: draft}});
  }
  const [books, setBooks] = useState<Artifact[]>([]);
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
      void api
        .artifacts({offset: 0, limit: 100})
        .then((page) => {
          if (live) setBooks(page.items.filter((a) => /\.xlsx$/i.test(a.path)));
        })
        .catch((e) => {
          if (live) handle(e);
        });
    }
    return () => {
      live = false;
      mounted.current = false;
    };
  }, [workbookId, handle]);
  async function submit() {
    if (busy || loading || reading || error || !draft.trim() || (workbookId && !file)) return;
    setBusy(true);
    try {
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
      const focus = selection
        ? t("优先处理工作表「{0}」中的 {1} 区域。", selection.sheet, bounds(selection).range)
        : "";
      chat.setInput(
        file
          ? [t("请先阅读附件，再按以下要求处理。保留原件。"), focus, draft].filter(Boolean).join("\n\n")
          : draft,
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

  return (
    <div className="xs-studio">
      <section>
        <h2>
          <FileSpreadsheet size={24} />
          {t("Excel 工作台")}
        </h2>
        <div className="xs-actions">
          {!workbookId && !file && (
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
              <Upload size={16} />
              {t("选择工作簿")}
            </FilePicker>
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
                  onClick={() =>
                    void saveResultBlob(revision.copy, revision.copy.name)
                      .then((result) => {
                        if (result !== null) setSaved(revision.copy);
                      })
                      .catch(handle)
                  }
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
            <Preview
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
        ) : (
          <>
            <h3>{t("最近的工作簿")}</h3>
            {!books.length && <p>{t("最近 100 个产物中没有工作簿。可选择本地文件或从模板开始。")}</p>}
            {books.map((book) => (
              <div key={book.id}>
                <Button
                  type="text"
                  onClick={() =>
                    navigate(`/office/excel/${encodeURIComponent(book.id)}`, {state: {excelPrompt: draft}})
                  }
                >
                  <FileSpreadsheet size={16} />
                  {artifactFilename(book.path)}
                </Button>
              </div>
            ))}
          </>
        )}
      </section>
      <section>
        <h3>{t("Excel 专家")}</h3>
        {file && (
          <AssistantTools
            selection={selection}
            clear={() => {
              if (!editing) select(undefined);
            }}
            append={(value) => setDraft((existing) => [existing.trim(), value].filter(Boolean).join("\n\n"))}
          />
        )}
        <TemplateCenter choose={setDraft} />
        <Textarea
          rows={10}
          aria-label={t("制表要求")}
          placeholder={t("描述数据来源、计算规则和希望生成的报表。")}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />
        <small>{t("发送后将新建对话，并附上所选工作簿。")}</small>
        <Button
          type="primary"
          disabled={!!editing || loading || busy || reading || error || !draft.trim()}
          onClick={() => void submit()}
        >
          <Send size={16} />
          {t("发送给 Excel 专家")}
        </Button>
      </section>
    </div>
  );
}
