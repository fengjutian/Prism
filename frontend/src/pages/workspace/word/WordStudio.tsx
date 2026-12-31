import {OfficeExport} from "../../../desktop/OfficeExport";
import {Button, FilePicker, Input, Modal, Pagination, Textarea} from "@prism/ui";
import {
  ArrowLeft,
  Eye,
  Maximize,
  Minimize,
  PenLine,
  Palette,
  ImagePlus,
  Download,
  Upload,
  FilePlus2,
  FileText,
  LayoutTemplate,
  Sparkles,
  ClipboardList,
  Landmark,
  Workflow,
  BriefcaseBusiness,
  FileSignature,
  ChartColumn,
  Target,
  CalendarDays,
  ListChecks,
  FlaskConical,
  ClipboardCheck,
  History,
  TrendingUp,
  Calculator,
  Users,
  Contact,
  GraduationCap,
  ArrowRightLeft,
  type LucideIcon,
} from "lucide-react";
import {useEffect, useRef, useState} from "react";
import {WordInsights} from "../../../features/artifact-center/word/preview/WordInsights";
import {useLocation, useNavigate, useParams} from "react-router-dom";
import {api, downloadArtifact, fetchArtifactBlob} from "../../../api";
import {WordPreview} from "../../../features/artifact-center/word/preview/WordPreview";
import {WordEditor} from "../../../features/artifact-center/word/editor/WordEditor";
import {blankWord} from "../../../features/artifact-center/word/document/docxEditing";
import {PromptAssistant} from "../../../features/prompt-engine/PromptAssistant";
import {usePreferences} from "../../../preferences/Preferences";
import {artifactFilename} from "@shared/media/artifactMedia";
import {fileSize} from "../../../shared/format";
import {useChat} from "../../../stores/chat";
import {useAuth} from "../../../stores/auth";
import {getApiBase} from "../../../client/config";
import {useWorkspace} from "../../../stores/workspace";
import {useUi} from "../../../stores/ui";
import type {Artifact} from "../../../types";
import {wordTaskPrompts, type WordCategory} from "./wordTaskPrompts";

function TemplateCategories({
  value,
  onChange,
}: {
  value: WordCategory;
  onChange: (category: WordCategory) => void;
}) {
  const {t} = usePreferences();
  return (
    <div className="ws-actions">
      {(
        [
          ["common", t("常用模板")],
          ["project", t("项目与技术")],
          ["business", t("经营与人事")],
        ] as const
      ).map(([id, label]) => (
        <Button
          key={id}
          size="small"
          type={value === id ? "primary" : "default"}
          aria-pressed={value === id}
          onClick={() => onChange(id)}
        >
          {label}
        </Button>
      ))}
    </div>
  );
}
import "./wordStudio.css";

const isDoc = (path: string) => /\.docx$/i.test(path);
const templateIcons: Record<string, LucideIcon> = {
  proposal: Target,
  weekly: CalendarDays,
  prd: ListChecks,
  testing: FlaskConical,
  acceptance: ClipboardCheck,
  review: History,
  monthly: TrendingUp,
  budget: Calculator,
  customer: Users,
  role: Contact,
  training: GraduationCap,
  handover: ArrowRightLeft,
  minutes: ClipboardList,
  official: Landmark,
  technical: Workflow,
  bid: BriefcaseBusiness,
  contract: FileSignature,
  research: ChartColumn,
};
export function WordStudio() {
  const {documentId} = useParams();
  const location = useLocation();
  return (
    <Studio
      key={location.key}
      id={documentId}
      initial={typeof location.state?.wordPrompt === "string" ? location.state.wordPrompt : ""}
    />
  );
}

const sessionDrafts = new WeakMap<object, Map<string, File>>();
const documentThreads = new WeakMap<object, Map<string, string[]>>();
function Studio({id, initial}: {id?: string; initial: string}) {
  const owner = useAuth((s) => s.me);
  const [ignored, setIgnored] = useState(false);
  const recovery = owner && id && !ignored ? sessionDrafts.get(owner)?.get(id) : undefined;
  function remember(next?: File) {
    setEdited(next);
    setIgnored(true);
    if (!owner || !id) return;
    const cache = sessionDrafts.get(owner) ?? new Map<string, File>();
    cache.delete(id);
    if (next) cache.set(id, next);
    let total = 0;
    for (const [key, file] of Array.from(cache).reverse()) {
      total += file.size;
      if (total > 64 * 1024 * 1024) cache.delete(key);
    }
    sessionDrafts.set(owner, cache);
  }
  const {t} = usePreferences();
  const navigate = useNavigate();
  const handle = useUi((s) => s.handle);
  const agents = useWorkspace((s) => s.agents);
  const loading = useWorkspace((s) => s.loading);
  const expert =
    agents.find((a) => a.name === "Word 专家") ??
    agents.find(
      (a) => a.skill_names?.includes("document-authoring") && a.skill_names.includes("office-documents"),
    );
  const [items, setItems] = useState<Artifact[]>([]);
  const [cursor, setCursor] = useState({offset: 0, limit: 10, filename: ""});
  const [total, setTotal] = useState(0);
  const recent = useRef<HTMLElement>(null);
  const [failed, setFailed] = useState(false);
  const [fetching, setFetching] = useState(true);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState<File>();
  const homeDraft = useState(initial);
  const localDraft = useState("");
  const [draft, setDraft] = file ? localDraft : homeDraft;
  const [edited, setEdited] = useState<File>();
  const [dirty, setDirty] = useState(false);
  const [editing, setEditing] = useState(false);
  const [revision, setRevision] = useState(0);
  const [unsaved, setUnsaved] = useState(false);
  const [pending, setPending] = useState<() => void>();
  function guard(action: () => void) {
    if (unsaved) setPending(() => action);
    else action();
  }
  function replaceFile(next?: File) {
    setUnsaved(false);
    setFile(next);
    setEdited(undefined);
    setDirty(false);
    setRevision((n) => n + 1);
  }
  const [writing, setWriting] = useState(Boolean(initial));
  const [selected, setSelected] = useState("");
  const [creating, setCreating] = useState(false);
  const [showExpert, setShowExpert] = useState(Boolean(id));
  const [immersive, setImmersive] = useState(false);
  const [toolbar, setToolbar] = useState<HTMLDivElement | null>(null);
  const [pageCount, setPageCount] = useState<number>();
  const [excerpt, setExcerpt] = useState("");
  useEffect(() => {
    if (!immersive) return;
    function exit(event: KeyboardEvent) {
      if (event.key === "Escape") setImmersive(false);
    }
    window.addEventListener("keydown", exit);
    return () => window.removeEventListener("keydown", exit);
  }, [immersive]);
  const editor = useRef<HTMLDivElement>(null);
  const [activeTemplate, setActiveTemplate] = useState<string>();
  const [category, setCategory] = useState<WordCategory>("common");
  const [templateDrafts, setTemplateDrafts] = useState<Record<string, string>>({});
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    let stale = false;
    setFetching(true);
    setFailed(false);
    async function read() {
      if (id) {
        const artifact = await api.artifact(id);
        if (artifact.id !== id || !isDoc(artifact.path)) throw new Error();
        if (!stale) setItems([artifact]);
        return;
      }
      const {offset, limit} = cursor;
      const result = await api.artifacts({...cursor, docx_only: true});
      if (stale) return;
      if (offset && offset >= result.total) {
        setCursor({...cursor, offset: Math.max(0, Math.ceil(result.total / limit) - 1) * limit});
        return;
      }
      setTotal(result.total);
      setItems(result.items.filter((item) => isDoc(item.path)));
    }
    void read()
      .catch(() => {
        if (!stale) setFailed(true);
      })
      .finally(() => {
        if (!stale) setFetching(false);
      });
    return () => {
      stale = true;
    };
  }, [id, cursor]);
  const item = id ? items[0] : undefined;
  const name = item ? artifactFilename(item.path) : file?.name;
  useEffect(() => {
    const filename = query.trim();
    if (id || filename === cursor.filename) return;
    const timer = setTimeout(() => setCursor((prev) => ({...prev, filename, offset: 0})), 250);
    return () => clearTimeout(timer);
  }, [id, query, cursor.filename]);
  function choose(text: string, key = "") {
    setDraft(text);
    setSelected(key);
    editor.current?.scrollIntoView?.({block: "nearest"});
    editor.current?.querySelector("textarea")?.focus();
  }
  async function submit() {
    if (busy || loading) return;
    setBusy(true);
    try {
      if (!expert) {
        const {agent} = await api.instantiateAgentTemplate("document-writer", {
          locale: "zh",
          name: "Word 专家",
        });
        useWorkspace.getState().upsert(agent);
        return;
      }
      if (!draft.trim() || (id && !item)) return;
      const attachment =
        edited ??
        (item
          ? new File([await fetchArtifactBlob(item.id)], artifactFilename(item.path), {
              type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            })
          : file);
      if (!mounted.current) return;
      const text = attachment ? [t("请先阅读附件，再按以下要求处理。保留原件。"), draft].join("\n\n") : draft;
      const conversation = await api.createConversation(expert.id, "craft");
      if (!mounted.current) return;
      useWorkspace.getState().addToDock(expert.id);
      useWorkspace.getState().setActive(expert.id);
      await useChat.getState().load(expert.id, conversation);
      if (!mounted.current) return;
      const chat = useChat.getState();
      if (chat.conversation?.id !== conversation.id || useWorkspace.getState().activeAgentId !== expert.id) {
        useUi.getState().setError(t("当前对话已变更，请重新发起任务。"));
        return;
      }
      chat.setInput(text);
      const sent = chat.send(attachment ? [attachment] : []);
      if (owner && id) {
        const threads = documentThreads.get(owner) ?? new Map<string, string[]>();
        threads.set(id, [...(threads.get(id) ?? []), conversation.id].slice(-3));
        documentThreads.set(owner, threads);
      }
      navigate("/chat");
      if (!(await sent) && !useUi.getState().error && !useChat.getState().interruptedReply) {
        useUi.getState().setError(t("未能启动任务，请重试。"));
      }
    } catch (error) {
      handle(error);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }
  const localEditor =
    name && (id || file) ? (
      <WordEditor
        key={revision}
        source={(id || file) as string | File}
        name={name}
        busy={busy}
        onChange={remember}
        recovery={recovery}
        expert={expert?.id}
        scope={owner?.key_id && id ? JSON.stringify([getApiBase(), owner.key_id, id]) : undefined}
        forget={() => remember()}
        onDirty={setDirty}
        onUnsaved={setUnsaved}
      />
    ) : null;
  const discardDialog = pending && (
    <Modal
      open
      title={t("放弃未保存的修改？")}
      okText={t("放弃修改")}
      cancelText={t("取消")}
      onCancel={() => setPending(undefined)}
      onOk={() => {
        setPending(undefined);
        pending();
      }}
    >
      {t("当前修改尚未另存。继续后将丢失本页的修改。")}
    </Modal>
  );
  const assistant = (
    <div className="ws-box ws-write" ref={editor}>
      <div className="word-studio-row">
        <strong>
          <Sparkles size={16} /> {t("Word 专家")}
        </strong>
        <PromptAssistant source={draft} hasAttachments={Boolean(name)} disabled={busy} onApply={setDraft} />
      </div>
      {name && (
        <div className="ws-expert-scroll">
          <div className="ws-actions ws-shortcuts">
            <Button
              icon={<FileSignature size={17} />}
              disabled={busy}
              onClick={() =>
                choose(
                  t(
                    "请先阅读附件并检查逻辑、重复内容和数据来源，保留事实和原有结构，润色正文并另存为可编辑的 DOCX。",
                  ),
                )
              }
            >
              {t("智能改稿")}
            </Button>
            <Button
              icon={<ChartColumn size={17} />}
              disabled={busy}
              onClick={() =>
                choose(
                  t(
                    "调用 word.report_status 读取 illustration_plan，逐项核对原表的指标、单位、时间顺序与来源。只对核实且有助理解的数据调用对应的 word.line_chart 或 word.add_chart，传入 title、labels、amounts，保留可编辑工作簿。流程或架构图仅使用有来源且可读取的素材，通过 word.picture 插入，缺图列出需求。保留原表，补充题注，渲染检查图文位置并交付 DOCX 副本。",
                  ),
                )
              }
            >
              {t("原生图表")}
            </Button>
            <Button
              icon={<Workflow size={17} />}
              disabled={busy}
              onClick={() =>
                choose(
                  t(
                    "先用 word.report_status 查缺章、重复段和数据来源，保留事实与原模板。调用 word.finalize 对副本自动排版并重新渲染，比较 quality_before 与 quality_delivered 的分项和总分。用 word.preview 和 word.render 核对 delivered 中的疑点页，检查遮挡、缺字和图片越界。退化时保留前一版，列出未解决的页码与原因，交付可编辑的 DOCX。缺少渲染器时明确说明，不推测分数。",
                  ),
                )
              }
            >
              {t("自动排版")}
            </Button>
            <Button
              icon={<Palette size={17} />}
              disabled={busy}
              onClick={() =>
                choose(t("请保留附件正文，统一标题层级、字体、段距和表格样式，检查分页并另存为 DOCX。"))
              }
            >
              {t("排版设计")}
            </Button>
            <Button
              icon={<ListChecks size={17} />}
              disabled={busy}
              onClick={() =>
                choose(
                  t("请检查附件的内容、排版与图表，按页码或章节列出问题和修改建议。只做审阅，不修改原文。"),
                )
              }
            >
              {t("质量检查")}
            </Button>
            <Button
              disabled={busy}
              icon={<ImagePlus size={17} />}
              onClick={() =>
                choose(
                  t(
                    "请为文档选择能解释正文的配图，标明插入位置、图注与素材来源。仅使用已授权且可读取的图片，缺图时列出需求，检查分页后另存副本。",
                  ),
                )
              }
            >
              {t("智能配图")}
            </Button>
            <Button
              disabled={busy}
              icon={<PenLine size={17} />}
              onClick={() =>
                choose(
                  t(
                    "请扩写论证不足的段落，保留原意和文风，补充依据、示例和过渡。缺少证据时标记待核实，列出改动位置并另存副本。",
                  ),
                )
              }
            >
              {t("内容扩写")}
            </Button>
            <Button
              disabled={busy}
              icon={<FileText size={17} />}
              onClick={() =>
                choose(
                  t(
                    "请按原文提炼一页摘要，列出结论、关键数据、风险与行动项，注明对应章节，不推测未提供的信息。",
                  ),
                )
              }
            >
              {t("文档摘要")}
            </Button>
          </div>
          <WordInsights
            onExcerpt={setExcerpt}
            id={id}
            file={edited ?? file}
            pages={edited || editing ? undefined : pageCount}
            history={owner && id ? documentThreads.get(owner)?.get(id) : undefined}
          />
        </div>
      )}
      {dirty ? (
        <small role="status">{t("请先应用或放弃当前修改。")}</small>
      ) : (
        edited && (
          <strong>
            {t("将发送修改稿")} · {edited.name}
            {owner && id && sessionDrafts.get(owner)?.has(id) && (
              <small>{t("已暂存修改，刷新或退出前请另存。")}</small>
            )}
          </strong>
        )
      )}
      <Textarea
        rows={6}
        disabled={busy}
        value={draft}
        aria-label={t("任务内容")}
        placeholder={name ? t("说明要修改的章节、内容或格式。") : t("输入文档主题、读者和交付要求。")}
        onChange={(e) => setDraft(e.target.value)}
      />
      <div className="word-studio-row">
        <small>
          {name
            ? t("上传的文档和修改要求将在发送时提交到新对话，原稿保留。")
            : t("发送后将在新对话中生成文档。")}
        </small>
        <Button
          type="primary"
          loading={busy}
          disabled={loading || busy || dirty || Boolean(expert && !draft.trim())}
          onClick={() => void submit()}
        >
          {expert ? t("发送给 Word 专家") : t("添加 Word 专家")}
        </Button>
      </div>
    </div>
  );
  const retry = failed && (
    <div role="alert">
      {id ? t("无法打开此 Word 文档。") : t("文档加载失败")}{" "}
      <Button onClick={() => setCursor({...cursor})}>{t("重试")}</Button>
    </div>
  );
  if (writing && !id && !file) {
    return (
      <div key="writing" className="workspace-page word-studio">
        <div className="ws-actions">
          <Button disabled={busy} icon={<ArrowLeft size={16} />} onClick={() => setWriting(false)}>
            {t("返回工作台")}
          </Button>
          <strong>{t("AI 写作")}</strong>
        </div>
        <div className="ws-compose">{assistant}</div>
      </div>
    );
  }
  if (activeTemplate !== undefined) {
    const options = wordTaskPrompts(t, category);
    const gallery = (
      <div className="ws-box ws-templates">
        <div className="ws-actions">
          <strong>{t("企业模板中心")}</strong>
          <TemplateCategories
            value={category}
            onChange={(next) => {
              setCategory(next);
              setActiveTemplate(wordTaskPrompts(t, next)[0][0]);
            }}
          />
        </div>
        <div className="ws-template-grid">
          {options.map(([key, label]) => {
            const Icon = templateIcons[key] ?? FileText;
            return (
              <Button
                key={key}
                icon={<Icon size={20} />}
                disabled={busy}
                aria-pressed={activeTemplate === key}
                type={activeTemplate === key ? "primary" : "default"}
                onClick={() => setActiveTemplate(key)}
              >
                {label}
              </Button>
            );
          })}
        </div>
      </div>
    );
    const template = options.find(([key]) => key === activeTemplate);
    const content = templateDrafts[activeTemplate] ?? template?.[2] ?? "";
    return (
      <div key="template-center" className="workspace-page word-studio">
        <div className="ws-actions">
          <Button icon={<ArrowLeft size={16} />} onClick={() => setActiveTemplate(undefined)}>
            {t("返回工作台")}
          </Button>
        </div>
        {gallery}
        {template && (
          <section className="ws-box ws-edit-body">
            <div className="word-studio-row">
              <strong>{template[1]}</strong>
              <Button
                type="primary"
                disabled={!content.trim()}
                onClick={() => {
                  setActiveTemplate(undefined);
                  setWriting(true);
                  choose(content, activeTemplate);
                  requestAnimationFrame(() => editor.current?.querySelector("textarea")?.focus());
                }}
              >
                {t("套用模板")}
              </Button>
            </div>
            <Textarea
              key={activeTemplate}
              aria-label={t("编辑模板")}
              rows={12}
              value={content}
              onChange={(e) => setTemplateDrafts({...templateDrafts, [activeTemplate]: e.target.value})}
            />
            <small>{t("确认后将要求填入 Word 专家写作区，由你检查并发送。")}</small>
          </section>
        )}
      </div>
    );
  }
  if (file)
    return (
      <div key="local-document" className="workspace-page word-studio">
        {discardDialog}
        <div className="word-studio-row">
          <div className="ws-actions">
            <Button
              disabled={busy}
              icon={<ArrowLeft size={16} />}
              onClick={() =>
                guard(() => {
                  setShowExpert(false);
                  localDraft[1]("");
                  replaceFile();
                })
              }
            >
              {t("返回工作台")}
            </Button>
            <strong>{file.name}</strong>
            <OfficeExport file={file} name={file.name} />
          </div>
          <Button
            icon={<Sparkles size={16} />}
            aria-expanded={showExpert}
            onClick={() => setShowExpert(!showExpert)}
          >
            {t("Word 专家")}
          </Button>
        </div>
        <div className={showExpert ? "ws-editor" : undefined}>
          <div className="ws-box">{localEditor}</div>
          {showExpert && assistant}
        </div>
      </div>
    );
  if (id)
    return (
      <div className={`workspace-page word-studio ws-detail${immersive ? " ws-immersive" : ""}`}>
        {discardDialog}
        <div className="ws-actions ws-detail-head">
          <Button
            type="text"
            title={t("返回工作台")}
            aria-label={t("返回工作台")}
            icon={<ArrowLeft size={18} />}
            onClick={() => guard(() => navigate("/office/word"))}
          />
          <FileText size={18} />
          <strong title={name}>{name}</strong>
          {item && name && <OfficeExport artifactId={item.id} name={name} />}
          {item && (
            <>
              <Button
                type="primary"
                icon={editing ? <Eye size={16} aria-hidden /> : <PenLine size={16} aria-hidden />}
                disabled={dirty || busy}
                onClick={() => setEditing((v) => !v)}
              >
                {editing ? t("原稿预览") : t("编辑文档")}
              </Button>
              {!editing && <div ref={setToolbar} />}
              <Button
                title={immersive ? t("退出全屏") : t("全屏")}
                aria-label={immersive ? t("退出全屏") : t("全屏")}
                onClick={() => setImmersive(!immersive)}
              >
                {immersive ? <Minimize size={16} /> : <Maximize size={16} />}
              </Button>
              <Button
                icon={<Sparkles size={16} />}
                aria-expanded={showExpert}
                onClick={() => setShowExpert(!showExpert)}
              >
                {t("Word 专家")}
              </Button>
            </>
          )}
        </div>
        {retry}
        {fetching && !item && (
          <div className="ws-sheet ws-wait ws-opening" role="status">
            <div className="ws-placeholder">
              <div aria-hidden="true" />
              {t("加载中…")}
            </div>
          </div>
        )}
        {item && (
          <div className={`ws-editor${editing ? "" : " ws-reading"}${showExpert ? "" : " ws-wide"}`}>
            <div className="ws-box">
              {!editing && (
                <WordPreview
                  excerpt={excerpt}
                  id={item.id}
                  filename={artifactFilename(item.path)}
                  studio
                  toolbar={toolbar}
                  onPages={setPageCount}
                />
              )}
              <div hidden={!editing}>{(editing || edited) && localEditor}</div>
            </div>
            {showExpert && assistant}
          </div>
        )}
      </div>
    );
  return (
    <div className="workspace-page word-studio ws-home">
      <section className="ws-box ws-recent" ref={recent} aria-busy={fetching}>
        <div className="word-studio-row">
          <h2>{t("最近文档")}</h2>
          <div className="ws-actions">
            <Input
              aria-label={t("按文件名搜索")}
              placeholder={t("按文件名搜索")}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <Button
              icon={<LayoutTemplate size={16} aria-hidden />}
              disabled={busy}
              onClick={() => {
                const group =
                  (["common", "project", "business"] as const).find((group) =>
                    wordTaskPrompts(t, group).some(([key]) => key === selected),
                  ) ?? "common";
                setCategory(group);
                setActiveTemplate(selected || "minutes");
              }}
            >
              {t("模板中心")}
            </Button>
            <Button
              type="primary"
              icon={<FilePlus2 size={16} />}
              disabled={busy}
              aria-haspopup="dialog"
              onClick={() => setCreating(true)}
            >
              {t("新建文档")}
            </Button>
          </div>
        </div>
        {creating && (
          <CreateWordDialog
            initial={draft}
            close={() => setCreating(false)}
            confirm={(result) => {
              setCreating(false);
              guard(() => {
                if ("file" in result) {
                  replaceFile(result.file);
                } else {
                  replaceFile();
                  setWriting(true);
                  choose(result.text, result.template);
                  requestAnimationFrame(() => editor.current?.querySelector("textarea")?.focus());
                }
              });
            }}
          />
        )}
        {!fetching && !failed && items.length > 0 && (
          <div className="ws-documents">
            {items.map((a) => (
              <div key={a.id} className="ws-item">
                <FileText size={19} aria-hidden="true" />
                <div className="ws-doc-info">
                  <strong title={artifactFilename(a.path)}>{artifactFilename(a.path)}</strong>
                  <small>
                    <time dateTime={a.created_at}>{new Date(a.created_at).toLocaleString()}</time>
                    <span>{fileSize(a.size_bytes)}</span>
                  </small>
                </div>
                <Button
                  size="small"
                  type="text"
                  onClick={() => guard(() => navigate(`/office/word/${encodeURIComponent(a.id)}`))}
                >
                  {t("打开")}
                </Button>
                <Button
                  type="text"
                  size="small"
                  title={t("下载 {0}", artifactFilename(a.path))}
                  icon={<Download size={16} aria-hidden />}
                  aria-label={t("下载 {0}", artifactFilename(a.path))}
                  onClick={() => void downloadArtifact(a.id, artifactFilename(a.path)).catch(handle)}
                />
              </div>
            ))}
          </div>
        )}
        {retry}
        {fetching
          ? t("加载中…")
          : !failed &&
            !items.length &&
            (cursor.filename ? t("未找到匹配的文档") : t("最近产物中暂未找到 Word 文档。"))}
        {total > 0 && !fetching && !failed && (
          <Pagination
            current={cursor.offset / cursor.limit + 1}
            pageSize={cursor.limit}
            total={total}
            showTotal={(count) => t("共 {0} 条", count)}
            onChange={(page, limit) => {
              setCursor({...cursor, limit, offset: (page - 1) * limit});
              recent.current?.querySelector(".ws-documents")?.scrollTo?.(0, 0);
            }}
          />
        )}
      </section>
    </div>
  );
}

type CreationResult = {file: File} | {text: string; template: string};
function CreateWordDialog({
  initial,
  close,
  confirm,
}: {
  initial: string;
  close: () => void;
  confirm: (result: CreationResult) => void;
}) {
  const {t} = usePreferences();
  const [mode, setMode] = useState<"blank" | "ai" | "template" | "import">("blank");
  const [name, setName] = useState("");
  const [draft, setDraft] = useState(initial);
  const [file, setFile] = useState<File>();
  const [invalid, setInvalid] = useState(false);
  const [selected, setSelected] = useState("");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [category, setCategory] = useState<WordCategory>("common");
  const templates = wordTaskPrompts(t, category);
  const text =
    mode === "ai" ? draft : (edits[selected] ?? templates.find(([key]) => key === selected)?.[2] ?? "");
  const stem = name
    .trim()
    .replace(/\.docx$/i, "")
    .replace(/[\\/:*?"<>|]/g, "_")
    .trim();
  const filename = stem ? stem + ".docx" : t("空白文档.docx");
  const modes = [
    ["blank", FileText, t("空白文档"), t("创建空白文档")],
    ["ai", Sparkles, t("AI 写作"), t("继续写作")],
    ["template", LayoutTemplate, t("模板中心"), t("套用模板")],
    ["import", Upload, t("导入文档"), t("导入文档")],
  ] as const;
  function accept() {
    if (mode === "blank") confirm({file: blankWord(filename)});
    else if (mode === "import") {
      if (file) confirm({file});
    } else if (text.trim()) confirm({text, template: mode === "template" ? selected : ""});
  }
  return (
    <Modal
      open
      width={620}
      className="ws-create-dialog"
      title={t("新建文档")}
      onCancel={close}
      footer={
        <>
          <Button onClick={close}>{t("取消")}</Button>
          <Button
            type="primary"
            disabled={mode === "import" ? !file : mode !== "blank" && !text.trim()}
            onClick={accept}
          >
            {modes.find(([key]) => key === mode)?.[3]}
          </Button>
        </>
      }
    >
      <div className="ws-create">
        <div className="ws-create-modes">
          {modes.map(([key, Icon, label]) => (
            <Button
              key={key}
              icon={<Icon size={19} />}
              aria-pressed={mode === key}
              onClick={() => setMode(key)}
            >
              {label}
            </Button>
          ))}
        </div>
        {mode === "blank" ? (
          <>
            <strong>{t("文档名称")}</strong>
            <Input
              aria-label={t("文档名称")}
              maxLength={80}
              placeholder={t("空白文档.docx")}
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.nativeEvent.isComposing) accept();
              }}
            />
            <small>{t("将在本地编辑 {0}，完成后可另存副本。", filename)}</small>
          </>
        ) : mode === "import" ? (
          <>
            <FilePicker
              accept=".docx"
              onFiles={(files) => {
                const next = files[0];
                if (!next) return;
                const valid = isDoc(next.name);
                setInvalid(!valid);
                setFile(valid ? next : undefined);
              }}
            >
              {t("选择文件")}
            </FilePicker>
            {invalid ? (
              <span role="alert">{t("只支持 DOCX 文件。")}</span>
            ) : (
              <small role="status">{file ? file.name : t("选择本地 DOCX 文件，原稿保留。")}</small>
            )}
          </>
        ) : (
          <>
            {mode === "template" && (
              <>
                <TemplateCategories
                  value={category}
                  onChange={(next) => {
                    setCategory(next);
                    setSelected(wordTaskPrompts(t, next)[0][0]);
                  }}
                />
                <div className="ws-create-templates">
                  {templates.map(([key, label]) => {
                    const Icon = templateIcons[key] ?? FileText;
                    return (
                      <Button
                        key={key}
                        icon={<Icon size={16} aria-hidden="true" />}
                        aria-pressed={key === selected}
                        onClick={() => setSelected(key)}
                      >
                        {label}
                      </Button>
                    );
                  })}
                </div>
              </>
            )}
            {(mode === "ai" || selected) && (
              <Textarea
                rows={6}
                aria-label={t("任务内容")}
                placeholder={t("输入文档主题、读者和交付要求。")}
                value={text}
                onChange={(e) =>
                  mode === "ai" ? setDraft(e.target.value) : setEdits({...edits, [selected]: e.target.value})
                }
              />
            )}
            <small>{t("确认后将要求填入 Word 专家写作区，由你检查并发送。")}</small>
          </>
        )}
      </div>
    </Modal>
  );
}
