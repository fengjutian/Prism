import {OfficeExport} from "../../../desktop/OfficeExport";
import {Button, FilePicker, Textarea} from "@prism/ui";
import {FileSpreadsheet, Upload, Send} from "lucide-react";
import {useState, useEffect, useRef, useMemo} from "react";
import {useNavigate, useLocation, useParams} from "react-router-dom";
import {artifactFilename} from "@shared/media/artifactMedia";
import {api, fetchArtifactBlob, downloadArtifact} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useWorkspace} from "../../../stores/workspace";
import {useUi} from "../../../stores/ui";
import {useChat} from "../../../stores/chat";
import type {Artifact} from "../../../types";
import {excelTaskPrompts} from "./excelTaskPrompts";
import {workbookPreview} from "./workbookPreview";
import "./excelStudio.css";

function Preview({file}: {file: File}) {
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
        if (live) setSheets(workbookPreview(new Uint8Array(data)));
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
            onClick={() => setIndex(i)}
          >
            {sheet.name}
          </Button>
        ))}
      </div>
      <small>{t("预览前 30 行及 A–P 列，显示原始值或公式，不重算。")}</small>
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
              {cols.map((c, i) => (
                <span key={c} title={row.cells[i]}>
                  {row.cells[i]}
                </span>
              ))}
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
    let live = true;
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
      chat.setInput(file ? [t("请先阅读附件，再按以下要求处理。保留原件。"), draft].join("\n\n") : draft);
      const sent = chat.send(file ? [file] : []);
      navigate("/chat");
      if (!(await sent) && !useUi.getState().error && !useChat.getState().interruptedReply)
        useUi.getState().setError(t("未能启动任务，请重试。"));
    } catch (e) {
      handle(e);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }
  const templates = excelTaskPrompts(t);
  return (
    <div className="xs-studio">
      <section>
        <h2>
          <FileSpreadsheet size={24} />
          {t("Excel 工作台")}
        </h2>
        <div className="xs-actions">
          {!workbookId && (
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
              disabled={busy}
              onClick={() => {
                setFile(undefined);
                navigate("/office/excel", {state: {excelPrompt: draft}});
              }}
            >
              {t("移除工作簿")}
            </Button>
          )}
          {file && <OfficeExport file={file} name={file.name} />}
          {workbookId && file && (
            <Button onClick={() => void downloadArtifact(workbookId, file.name).catch(handle)}>
              {t("下载")}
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
            <Preview file={file} />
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
        <div className="xs-actions">
          {templates.map(([key, label, prompt]) => (
            <Button key={key} size="small" onClick={() => setDraft(prompt)}>
              {label}
            </Button>
          ))}
        </div>
        {file && (
          <div className="xs-actions">
            <Button
              size="small"
              onClick={() =>
                setDraft(t("检查工作簿中的公式引用、缺失值和重复行，列出工作表和单元格位置，不修改原件。"))
              }
            >
              {t("核查数据")}
            </Button>
          </div>
        )}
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
          disabled={loading || busy || reading || error || !draft.trim()}
          onClick={() => void submit()}
        >
          <Send size={16} />
          {t("发送给 Excel 专家")}
        </Button>
      </section>
    </div>
  );
}
