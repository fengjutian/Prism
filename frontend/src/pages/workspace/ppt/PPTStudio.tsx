import {OfficeExport} from "../../../desktop/OfficeExport";
import {PPTCanvas, PPTShow} from "./PPTCanvas";
import {PPTAssistant} from "./PPTAssistant";
import {usePPTDrafts, type Original, type Draft} from "./PPTDrafts";
import {layoutOf} from "./PPTDocument";
import {Tabs} from "@prism/ui";
import {saveResultBlob} from "../../../api";
import {Button, FilePicker, Input, Modal, Pagination, Spin, Textarea, UnstyledButton} from "@prism/ui";
import {
  ArrowLeft,
  ArrowUp,
  ArrowDown,
  ChevronLeft,
  ChevronRight,
  Undo2,
  Redo2,
  Copy,
  Download,
  FilePlus2,
  LayoutTemplate,
  Presentation,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {type CSSProperties, useEffect, useRef, useState} from "react";
import {useLocation, useNavigate} from "react-router-dom";
import {api, downloadArtifact, fetchArtifactBlob} from "../../../api";
import {RunFilePreview} from "../../../features/chat/messages/RunEvidence";
import {usePreferences} from "../../../preferences/Preferences";
import {artifactFilename} from "@shared/media/artifactMedia";
import {fileSize} from "../../../shared/format";
import {useChat} from "../../../stores/chat";
import {useAuth} from "../../../stores/auth";
import {getApiBase} from "../../../client/config";
import {useUi} from "../../../stores/ui";
import {useWorkspace} from "../../../stores/workspace";
import type {Artifact} from "../../../types";
import {buildPPT, fromOutline, readPPT, themes, type PPTSlide} from "./PPTDocument";
import "../word/wordStudio.css";
import "./PPTStudio.css";

const blank = {title: "", body: ""};
type Snapshot = {slides: PPTSlide[]; index: number; theme: number};
export default function PPTStudio() {
  const me = useAuth((state) => state.me);
  return <PPTWorkspace key={JSON.stringify([getApiBase(), me?.key_id, me?.impersonator])} />;
}

function PPTWorkspace() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const location = useLocation();
  const [slides, setSlides] = useState<PPTSlide[]>(() => fromOutline(location.state?.pptPrompt ?? ""));
  const [editing, setEditing] = useState(slides.length > 0);
  const [index, setIndex] = useState(0);
  const [theme, setTheme] = useState(0);
  const [name, setName] = useState("");
  const [draftId, setDraftId] = useState(() => crypto.randomUUID() as string);
  const [original, setOriginal] = useState<Original>();
  const [compare, setCompare] = useState(false);
  const [show, setShow] = useState<number>();
  const [thumbs, setThumbs] = useState(true);
  const [tab, setTab] = useState("content");
  const [selected, setSelected] = useState<number[]>([]);
  const [review, setReview] = useState(false);
  const [discard, setDiscard] = useState<string>();
  const drafts = usePPTDrafts({id: draftId, slides, name, index, theme, original}, editing);
  const [mode, setMode] = useState<"new" | "templates" | "outline" | "import">();
  const [outline, setOutline] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [files, setFiles] = useState<Artifact[]>();
  const [preview, setPreview] = useState<Artifact>();
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(true);
  const handle = useUi((s) => s.handle);
  const agents = useWorkspace((s) => s.agents);
  const loading = useWorkspace((s) => s.loading);
  const expert =
    agents.find((a) => a.name === "PPT 专家") ??
    agents.find((a) => ["演示文稿专家", "Presentation Builder"].includes(a.name)) ??
    agents.find((a) => a.skill_names?.includes("deck-authoring"));
  const templates = [
    [t("经营汇报"), t("季度结论\n核心指标与目标差距\n原因分析\n下季度行动计划")],
    [t("项目提案"), t("项目背景\n用户需求\n解决方案\n里程碑与预算\n待决策事项")],
    [t("产品发布"), t("产品愿景\n用户痛点\n核心功能\n场景演示\n发布计划")],
    [t("团队培训"), t("学习目标\n情境案例\n操作示范\n分组练习\n课后行动")],
  ];
  const palette = [t("海军蓝"), t("紫罗兰"), t("赤陶橙"), t("松石绿")];
  const colors = (i: number) => ({"--deck": themes[i].base, "--stripe": themes[i].accent}) as CSSProperties;
  useEffect(() => {
    if (!refresh) return;
    let active = true;
    setFailed(false);
    setFiles(undefined);
    async function load() {
      const items: Artifact[] = [];
      let offset = 0;
      while (active) {
        const result = await api.artifacts({filename: ".pptx", limit: 50, offset});
        if (!active) return;
        items.push(...result.items.filter((file) => /\.pptx$/i.test(file.path)));
        offset += result.items.length;
        if (!result.items.length || offset >= result.total) break;
      }
      if (active) setFiles(items);
    }
    load()
      .catch((e) => {
        if (active) {
          setFailed(true);
          handle(e);
        }
      })
      .finally(() => {
        if (active) setRefresh(false);
      });
    return () => {
      active = false;
    };
  }, [refresh, handle]);
  const results =
    files?.filter((f) => artifactFilename(f.path).toLowerCase().includes(query.trim().toLowerCase())) ?? [];
  const current = slides[index] ?? blank;
  const content = slides.map((s) =>
    [s.title, s.body].filter(Boolean).join(" ").replace(/\r?\n/g, " ").trim(),
  );
  const valid = content.length > 0 && content.every(Boolean);
  const rail = useRef<HTMLOListElement>(null);
  const [past, setPast] = useState<Snapshot[]>([]);
  const [future, setFuture] = useState<Snapshot[]>([]);
  const typing = useRef(false);
  useEffect(() => {
    if (editing) rail.current?.children[index]?.scrollIntoView?.({block: "nearest"});
  }, [index, editing]);
  function remember() {
    setSelected([]);
    setPast((previous) => [...previous.slice(-49), {slides, index, theme}]);
    setFuture([]);
    typing.current = false;
  }
  function travel(back: boolean) {
    const stack = back ? past : future;
    const target = stack.at(-1);
    if (!target) return;
    (back ? setPast : setFuture)(stack.slice(0, -1));
    (back ? setFuture : setPast)((previous) => [...previous, {slides, index, theme}]);
    typing.current = false;
    setSelected([]);
    setSlides(target.slides);
    setIndex(target.index);
    setTheme(target.theme);
  }
  function open(next: PPTSlide[], title = "", style = 0, restored?: Draft) {
    setSelected([]);
    setTab("content");
    setDraftId(restored?.id ?? crypto.randomUUID());
    setOriginal(restored?.original);
    setPast([]);
    setFuture([]);
    typing.current = false;
    setSlides(next);
    setName(title);
    setTheme(style);
    setIndex(restored?.index ?? 0);
    setMode(undefined);
    setError("");
    setEditing(true);
  }
  async function loadFile(file: File | Artifact) {
    setBusy(true);
    setError("");
    try {
      const blob = "id" in file ? await fetchArtifactBlob(file.id) : file;
      const filename = "id" in file ? artifactFilename(file.path) : file.name;
      if (blob.size > 50 * 1024 * 1024) throw new Error();
      const imported = (await readPPT(await blob.arrayBuffer())).map((slide, sourceIndex) => ({
        ...slide,
        sourceIndex,
      }));
      open(imported, filename.replace(/\.pptx$/i, ""));
      setOriginal({name: filename, slides: imported, ...("id" in file ? {artifactId: file.id} : {file})});
    } catch {
      setError(t("无法导入，请选择 50 MB 以内的有效 PPTX 文件。"));
    } finally {
      setBusy(false);
    }
  }
  function update(patch: Partial<PPTSlide>) {
    if (!typing.current) remember();
    typing.current = true;
    setSlides(slides.map((s, i) => (i === index ? {...s, ...patch} : s)));
  }
  function insert(value: PPTSlide) {
    remember();
    const next = slides.slice();
    next.splice(index + 1, 0, value);
    setSlides(next);
    setIndex(index + 1);
  }
  function move(to: number) {
    remember();
    const next = slides.slice();
    next.splice(index, 1);
    next.splice(to, 0, current);
    setSlides(next);
    setIndex(to);
  }
  function drop(from: number, to: number) {
    if (!slides[from] || from === to) return;
    const positions = selected.includes(from) ? selected : [from];
    if (positions.includes(to)) return;
    const moving = slides.filter((_, i) => positions.includes(i));
    const remaining = slides.filter((_, i) => !positions.includes(i));
    const at = to - positions.filter((i) => i < to).length + (from < to ? 1 : 0);
    remaining.splice(at, 0, ...moving);
    remember();
    setSlides(remaining);
    setIndex(at);
  }
  const issues = slides.flatMap((slide, i) => {
    const lines = slide.body
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const problems: string[] = [];
    if (!content[i]) problems.push(t("空白页"));
    if (slide.title.trim() && slides.slice(0, i).some((p) => p.title.trim() === slide.title.trim()))
      problems.push(t("标题重复"));
    if (
      lines.some((line, n) =>
        lines.some((other, m) => n !== m && (line === other || (line.length >= 6 && other.includes(line)))),
      ) ||
      (slide.body.trim() && slides.slice(0, i).some((p) => p.body.trim() === slide.body.trim()))
    )
      problems.push(t("正文可能重复"));
    if (slide.title.length > 55 || slide.body.length > 200 || lines.length > 9)
      problems.push(t("文字较多，请检查排版"));
    return problems.map((problem) => ({i, problem}));
  });
  const originalSlide = current.sourceIndex === undefined ? undefined : original?.slides[current.sourceIndex];
  const duration = slides.reduce((sum, item) => sum + (item.seconds ?? 0), 0);
  async function save() {
    setBusy(true);
    try {
      const deck = await buildPPT(slides, theme);
      const filename = (name.trim() || t("未命名演示文稿"))
        .replace(/[\\/:*?"<>|]/g, "-")
        .replace(/\.pptx$/i, "");
      const output =
        original?.name.toLowerCase() === `${filename}.pptx`.toLowerCase()
          ? `${filename}_${t("编辑稿")}.pptx`
          : `${filename}.pptx`;
      await saveResultBlob((await deck.write({outputType: "blob"})) as Blob, output);
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
    }
  }
  async function start() {
    setBusy(true);
    try {
      const agent =
        expert ??
        (await api.instantiateAgentTemplate("deck-builder", {locale: "zh", name: "PPT 专家"})).agent;
      const workspace = useWorkspace.getState();
      if (!expert) workspace.upsert(agent);
      workspace.addToDock(agent.id);
      workspace.setActive(agent.id);
      useChat
        .getState()
        .setPendingPrompt(
          t("演示文稿：{0}，配色：{1}。", name || slides[0].title, palette[theme]) +
            "\n" +
            t("按以下大纲生成可编辑的 PPTX，每行一页，保留顺序。\n{0}", content.join("\n")),
        );
      useChat.getState().setPendingTaskId("make-deck");
      navigate("/chat");
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
    }
  }
  const gallery = (
    <div className="ppt-gallery">
      {templates.map(([title, text], i) => (
        <UnstyledButton
          key={title}
          style={colors(i)}
          disabled={busy}
          onClick={() => open(fromOutline(text), title, i)}
        >
          <span>{title}</span>
          <small>{t("{0} 页 · {1}", text.split("\n").length, palette[i])}</small>
        </UnstyledButton>
      ))}
    </div>
  );
  if (editing)
    return (
      <div className="workspace-page word-studio ppt-studio" style={colors(theme)}>
        <div className="ppt-toolbar">
          <div className="ws-actions ppt-name">
            <Button disabled={busy} icon={<ArrowLeft size={16} />} onClick={() => setEditing(false)}>
              {t("最近的 PPT")}
            </Button>
            <Input
              aria-label={t("演示文稿名称")}
              placeholder={t("未命名演示文稿")}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div className="ws-actions ppt-tools">
            <small role="status">
              {drafts.status === "saved"
                ? t("已保存到本机")
                : drafts.status === "saving"
                  ? t("正在保存…")
                  : t("未能自动保存，请导出")}
            </small>
            <Button onClick={() => setShow(0)}>{t("从头放映")}</Button>
            <Button onClick={() => setShow(index)}>{t("从当前页放映")}</Button>
            <Button onClick={() => setReview(true)}>{t("审阅 · {0}", issues.length)}</Button>
            {original && (
              <OfficeExport file={original.file} artifactId={original.artifactId} name={original.name} />
            )}
            {original && <Button onClick={() => setCompare(true)}>{t("对比原稿")}</Button>}
            <Button
              aria-label={t("撤销编辑")}
              title={t("撤销编辑")}
              disabled={!past.length}
              icon={<Undo2 size={16} />}
              onClick={() => travel(true)}
            />
            <Button
              aria-label={t("重做编辑")}
              title={t("重做编辑")}
              disabled={!future.length}
              icon={<Redo2 size={16} />}
              onClick={() => travel(false)}
            />
            <Button
              icon={<Download size={16} />}
              disabled={busy}
              onClick={() => (issues.length ? setReview(true) : void save())}
            >
              {t("导出 PPTX")}
            </Button>
            <Button type="primary" disabled={!valid || loading || busy} onClick={start}>
              {expert ? t("在对话中确认生成") : t("创建 PPT 专家并继续")}
            </Button>
          </div>
        </div>
        <div className="ppt-editor">
          <section className="ws-box ppt-rail">
            <div className="ws-actions">
              <Button
                size="small"
                aria-pressed={thumbs}
                type={thumbs ? "primary" : "default"}
                onClick={() => setThumbs(true)}
              >
                {t("缩略图")}
              </Button>
              <Button
                size="small"
                aria-pressed={!thumbs}
                type={thumbs ? "default" : "primary"}
                onClick={() => setThumbs(false)}
              >
                {t("大纲")}
              </Button>
            </div>
            <small>{t("拖动排序，Ctrl 或 Shift 多选")}</small>
            <ol className="ppt-slides" ref={rail}>
              {slides.map((slide, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: Slide numbers identify positions in the outline.
                <li key={i}>
                  <UnstyledButton
                    draggable
                    aria-label={t("第 {0} 页：{1}", i + 1, slide.title || t("无标题"))}
                    aria-pressed={selected.length ? selected.includes(i) : i === index}
                    onDragStart={(e) => e.dataTransfer.setData("application/x-prism-slide", String(i))}
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={(e) => {
                      e.preventDefault();
                      const raw = e.dataTransfer.getData("application/x-prism-slide");
                      if (/^\d+$/.test(raw)) drop(Number(raw), i);
                    }}
                    onClick={(e) => {
                      if (e.shiftKey)
                        setSelected(
                          slides
                            .map((_, n) => n)
                            .filter((n) => n >= Math.min(index, i) && n <= Math.max(index, i)),
                        );
                      else if (e.ctrlKey || e.metaKey) {
                        const group = selected.length ? selected : [index];
                        const next = group.includes(i) ? group.filter((n) => n !== i) : [...group, i];
                        setSelected(next);
                        if (next.length && !next.includes(i)) {
                          setIndex(next[next.length - 1]);
                          return;
                        }
                      } else setSelected([]);
                      setIndex(i);
                    }}
                  >
                    <strong>{i + 1}</strong>
                    {thumbs ? (
                      <div className="ppt-mini">
                        <PPTCanvas slide={slide} index={i} />
                      </div>
                    ) : (
                      <span title={slide.title}>{slide.title || t("无标题")}</span>
                    )}
                  </UnstyledButton>
                </li>
              ))}
            </ol>
            <Button icon={<FilePlus2 size={16} />} onClick={() => insert(blank)}>
              {t("新增幻灯片")}
            </Button>
          </section>
          <section className="ws-box ppt-stage">
            <div className="word-studio-row">
              <div className="ws-actions ppt-pager">
                <Button
                  size="small"
                  aria-label={t("上一页")}
                  disabled={!index}
                  icon={<ChevronLeft size={16} />}
                  onClick={() => {
                    setSelected([]);
                    setIndex(index - 1);
                  }}
                />
                <strong>{t("第 {0} 页，共 {1} 页", index + 1, slides.length)}</strong>
                <Button
                  size="small"
                  aria-label={t("下一页")}
                  disabled={index === slides.length - 1}
                  icon={<ChevronRight size={16} />}
                  onClick={() => {
                    setSelected([]);
                    setIndex(index + 1);
                  }}
                />
              </div>
              <div className="ws-actions">
                <Button
                  size="small"
                  aria-label={t("上移")}
                  icon={<ArrowUp size={15} />}
                  disabled={!index}
                  onClick={() => move(index - 1)}
                />
                <Button
                  size="small"
                  aria-label={t("下移")}
                  icon={<ArrowDown size={15} />}
                  disabled={index === slides.length - 1}
                  onClick={() => move(index + 1)}
                />
                <Button
                  size="small"
                  aria-label={t("复制幻灯片")}
                  icon={<Copy size={15} />}
                  onClick={() => insert(current)}
                />
                <Button
                  size="small"
                  aria-label={selected.length > 1 ? t("删除选中页（{0}）", selected.length) : t("删除幻灯片")}
                  icon={<Trash2 size={15} />}
                  disabled={slides.length === 1 || selected.length === slides.length}
                  onClick={() => {
                    remember();
                    const next = slides.filter((_, i) =>
                      selected.length ? !selected.includes(i) : i !== index,
                    );
                    setSlides(next);
                    setIndex(Math.min(index, next.length - 1));
                  }}
                />
              </div>
            </div>
            <div className="ppt-frame">
              <PPTCanvas
                key={index}
                slide={current}
                index={index}
                update={update}
                finish={() => {
                  typing.current = false;
                }}
              />
            </div>
            <div className="ws-actions ppt-palette">
              {palette.map((label, i) => (
                <Button
                  size="small"
                  key={label}
                  aria-pressed={theme === i}
                  type={theme === i ? "primary" : "default"}
                  icon={<span className="ppt-swatch" style={{background: themes[i].base}} />}
                  onClick={() => {
                    if (theme !== i) {
                      remember();
                      setTheme(i);
                    }
                  }}
                >
                  {label}
                </Button>
              ))}
            </div>
          </section>
          <section className="ws-box ppt-fields">
            <Tabs
              size="small"
              activeKey={tab}
              onChange={setTab}
              items={[
                {key: "content", label: t("内容")},
                {key: "style", label: t("样式")},
                {key: "ai", label: t("AI 助手")},
              ]}
            />
            {tab === "content" ? (
              <>
                <strong>{t("幻灯片标题")}</strong>
                <Textarea
                  rows={2}
                  onBlur={() => {
                    typing.current = false;
                  }}
                  aria-label={t("幻灯片标题")}
                  value={current.title}
                  onChange={(e) => update({title: e.target.value})}
                />
                <strong>{t("正文要点")}</strong>
                <Textarea
                  rows={6}
                  className="ppt-body"
                  onBlur={() => {
                    typing.current = false;
                  }}
                  aria-label={t("正文要点")}
                  value={current.body}
                  onChange={(e) => update({body: e.target.value})}
                />
                {!valid && <small>{t("请为每页填写标题或正文。")}</small>}
                <strong>{t("演讲者备注")}</strong>
                <Textarea
                  rows={3}
                  aria-label={t("演讲者备注")}
                  value={current.notes ?? ""}
                  onBlur={() => {
                    typing.current = false;
                  }}
                  onChange={(e) => update({notes: e.target.value})}
                />
                <strong>{t("本页时长（秒）")}</strong>
                <Input
                  type="number"
                  min={0}
                  max={3600}
                  aria-label={t("本页时长（秒）")}
                  value={String(current.seconds ?? 0)}
                  onBlur={() => {
                    typing.current = false;
                  }}
                  onChange={(e) =>
                    update({seconds: Math.min(3600, Math.max(0, Math.round(Number(e.target.value))))})
                  }
                />
                <small>{t("已设置时长共 {0} 分 {1} 秒", Math.floor(duration / 60), duration % 60)}</small>
              </>
            ) : tab === "style" ? (
              <>
                <strong>{t("页面布局")}</strong>
                <div className="ws-actions">
                  {(["cover", "body", "split", "cards", "end"] as const).map((layout, i) => (
                    <Button
                      key={layout}
                      type={layoutOf(current, index) === layout ? "primary" : "default"}
                      onClick={() => {
                        update({layout});
                        typing.current = false;
                      }}
                    >
                      {[t("封面"), t("正文"), t("双栏"), t("要点卡片"), t("结束页")][i]}
                    </Button>
                  ))}
                </div>
                <small>{t("卡片按正文换行分组，最多三栏。")}</small>
                <strong>{t("标题字号")}</strong>
                <div className="ws-actions">
                  {[22, 28, 34, 40].map((fontSize) => (
                    <Button
                      key={fontSize}
                      type={
                        (current.fontSize ?? (current.title.length > 55 ? 22 : 34)) === fontSize
                          ? "primary"
                          : "default"
                      }
                      onClick={() => {
                        update({fontSize});
                        typing.current = false;
                      }}
                    >
                      {fontSize}
                    </Button>
                  ))}
                </div>
                <strong>{t("对齐方式")}</strong>
                <div className="ws-actions">
                  {(["left", "center", "right"] as const).map((align, i) => (
                    <Button
                      key={align}
                      type={
                        (current.align ?? (layoutOf(current, index) === "end" ? "center" : "left")) === align
                          ? "primary"
                          : "default"
                      }
                      onClick={() => {
                        update({align});
                        typing.current = false;
                      }}
                    >
                      {[t("左对齐"), t("居中"), t("右对齐")][i]}
                    </Button>
                  ))}
                </div>
              </>
            ) : (
              <PPTAssistant
                key={index}
                slide={current}
                index={index}
                agentId={expert?.id}
                apply={(pages) => {
                  remember();
                  const next = slides.slice();
                  next.splice(index, 1, ...pages);
                  setSlides(next);
                  setTab("content");
                }}
              />
            )}
          </section>
        </div>
        {show !== undefined && (
          <PPTShow
            start={show}
            slides={slides}
            theme={theme}
            close={(n) => {
              setShow(undefined);
              setIndex(n);
            }}
          />
        )}
        {compare && original && (
          <Modal open width={880} title={t("对比原稿")} onCancel={() => setCompare(false)} footer={null}>
            <div className="ppt-compare">
              <section>
                <h3>{t("原稿文字")}</h3>
                <strong>{originalSlide?.title ?? t("新增幻灯片")}</strong>
                <p>{originalSlide?.body}</p>
              </section>
              <section>
                <h3>{t("编辑稿")}</h3>
                <strong>{current.title}</strong>
                <p>{current.body}</p>
              </section>
            </div>
            <Button
              onClick={() => {
                if (original.file) void saveResultBlob(original.file, original.name).catch(handle);
                else if (original.artifactId)
                  void downloadArtifact(original.artifactId, original.name).catch(handle);
              }}
            >
              {t("下载原稿")}
            </Button>
          </Modal>
        )}
        {review && (
          <Modal
            open
            title={t("导出前检查")}
            onCancel={() => setReview(false)}
            footer={
              <Button
                disabled={!valid || busy}
                onClick={() => {
                  setReview(false);
                  void save();
                }}
              >
                {t("导出 PPTX")}
              </Button>
            }
          >
            <div className="ws-actions">
              {!issues.length && t("未发现空白页、重复文字或过长内容。")}
              {issues.map(({i, problem}) => (
                <Button
                  key={i + problem}
                  onClick={() => {
                    setIndex(i);
                    setSelected([]);
                    setReview(false);
                  }}
                >
                  {t("第 {0} 页：{1}", i + 1, problem)}
                </Button>
              ))}
            </div>
          </Modal>
        )}
      </div>
    );

  const warning = t("仅提取文字并重新排版，不保留原图、图表和动画。");
  return (
    <div className="workspace-page word-studio ws-home ppt-studio">
      <section className="ws-box ws-recent" aria-busy={refresh}>
        <div className="word-studio-row">
          <h2>{t("最近的 PPT")}</h2>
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
            <Button
              icon={<RefreshCw size={16} />}
              aria-label={t("刷新")}
              disabled={refresh}
              onClick={() => {
                setPage(1);
                setRefresh(true);
              }}
            />
            <Button disabled={busy} icon={<LayoutTemplate size={16} />} onClick={() => setMode("templates")}>
              {t("模板中心")}
            </Button>
            <Button
              disabled={busy}
              icon={<FilePlus2 size={16} />}
              type="primary"
              onClick={() => {
                setMode("new");
                setError("");
              }}
            >
              {t("新建演示文稿")}
            </Button>
          </div>
        </div>
        {slides.length > 0 && (
          <div className="ws-actions">
            <Button onClick={() => setEditing(true)}>{t("继续编辑草稿")}</Button>
            <small>{name || slides[0].title}</small>
          </div>
        )}
        {slides.length > 0 && drafts.status !== "saved" && (
          <small>{t("新建或导入会替换当前草稿，请先导出。")}</small>
        )}
        {drafts.items
          .filter((d) => d.id !== draftId || !slides.length)
          .map((d) => (
            <div className="ws-actions" key={d.id}>
              <Button onClick={() => open(d.slides, d.name, d.theme, d)}>{t("恢复草稿")}</Button>
              <strong>{d.name || d.slides[0].title || t("未命名演示文稿")}</strong>
              <small>{new Date(d.updated).toLocaleString()}</small>
              <Button size="small" onClick={() => setDiscard(d.id)}>
                {t("删除草稿")}
              </Button>
            </div>
          ))}
        {discard && (
          <Modal
            open
            title={t("删除草稿")}
            onCancel={() => setDiscard(undefined)}
            footer={
              <Button
                onClick={() => {
                  void drafts.remove(discard);
                  setDiscard(undefined);
                }}
              >
                {t("删除")}
              </Button>
            }
          >
            {t("确认删除本机草稿及其本地原稿副本？")}
          </Modal>
        )}
        {error && !mode && <span role="alert">{error}</span>}
        {failed ? (
          t("加载失败")
        ) : refresh ? (
          <Spin />
        ) : results.length ? (
          <>
            <div className="ws-documents">
              {results.slice((page - 1) * pageSize, page * pageSize).map((file) => (
                <div key={file.id} className="ws-item">
                  <Presentation size={19} />
                  <div className="ws-doc-info">
                    <strong>{artifactFilename(file.path)}</strong>
                    <small>
                      <time dateTime={file.created_at}>{new Date(file.created_at).toLocaleString()}</time>
                      <span>{fileSize(file.size_bytes)}</span>
                    </small>
                  </div>
                  <Button size="small" type="text" onClick={() => setPreview(file)}>
                    {t("预览")}
                  </Button>
                  <Button size="small" disabled={busy} onClick={() => loadFile(file)}>
                    {t("导入文字")}
                  </Button>
                  <Button
                    size="small"
                    onClick={() => void downloadArtifact(file.id, artifactFilename(file.path)).catch(handle)}
                  >
                    {t("下载")}
                  </Button>
                </div>
              ))}
            </div>
            <small>{warning}</small>
            <Pagination
              current={page}
              pageSize={pageSize}
              total={results.length}
              onChange={(next, size) => {
                setPage(next);
                setPageSize(size);
              }}
            />
          </>
        ) : query.trim() ? (
          t("未找到匹配的文档")
        ) : (
          <div className="ppt-start">
            <h3>{t("从模板开始")}</h3>
            {gallery}
            <small>{t("暂无 PPTX 文件，可新建演示文稿或导入本地文件。")}</small>
          </div>
        )}
      </section>
      {mode && (
        <Modal
          open
          width={720}
          title={mode === "templates" ? t("模板中心") : t("新建演示文稿")}
          onCancel={() => setMode(undefined)}
          footer={null}
        >
          <div className="ws-create">
            <div className="ws-create-modes">
              <Button disabled={busy} onClick={() => open([blank])}>
                {t("空白演示文稿")}
              </Button>
              <Button aria-pressed={mode === "outline"} onClick={() => setMode("outline")}>
                {t("粘贴大纲")}
              </Button>
              <Button aria-pressed={mode === "templates"} onClick={() => setMode("templates")}>
                {t("模板中心")}
              </Button>
              <Button aria-pressed={mode === "import"} onClick={() => setMode("import")}>
                {t("导入 PPTX")}
              </Button>
            </div>
            {slides.length > 0 && drafts.status !== "saved" && (
              <small>{t("新建或导入会替换当前草稿，请先导出。")}</small>
            )}
            {mode === "outline" ? (
              <>
                <Textarea
                  aria-label={t("演示大纲")}
                  rows={8}
                  placeholder={t("每行对应一页幻灯片，可填写标题、要点和讲解时间。")}
                  value={outline}
                  onChange={(e) => setOutline(e.target.value)}
                />
                <Button type="primary" disabled={!outline.trim()} onClick={() => open(fromOutline(outline))}>
                  {t("开始编辑")}
                </Button>
              </>
            ) : mode === "import" ? (
              <>
                <small>{warning}</small>
                <FilePicker
                  accept=".pptx"
                  disabled={busy}
                  onFiles={(files) => {
                    if (files[0]) void loadFile(files[0]);
                  }}
                >
                  {t("选择文件")}
                </FilePicker>
                {error && <span role="alert">{error}</span>}
              </>
            ) : (
              gallery
            )}
          </div>
        </Modal>
      )}
      {preview && (
        <RunFilePreview
          id={preview.id}
          filename={artifactFilename(preview.path)}
          close={() => setPreview(undefined)}
        />
      )}
    </div>
  );
}
