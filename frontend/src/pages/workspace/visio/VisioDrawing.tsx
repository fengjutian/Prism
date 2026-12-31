import {OfficeExport} from "../../../desktop/OfficeExport";
import {VisioFlow} from "./VisioFlow";
import "./visioDrawing.css";
import {Button, Select, Textarea} from "@prism/ui";
import {
  ArrowLeft,
  PanelRightClose,
  PanelRightOpen,
  LayoutGrid,
  Route,
  ListChecks,
  Palette,
  Undo2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {useEffect, useState, useRef} from "react";
import {useNavigate} from "react-router-dom";
import {api, downloadArtifact, fetchArtifactBlob} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import {useUi} from "../../../stores/ui";
import type {Agent, Artifact} from "../../../types";
import {artifactFilename} from "@shared/media/artifactMedia";
import {drawingPages} from "./visioPreview";

export function VisioSubmit({
  agent,
  prompt,
  file,
  disabled = false,
  onBusy,
}: {
  agent?: Agent;
  prompt: string;
  file?: File;
  disabled?: boolean;
  onBusy: (busy: boolean) => void;
}) {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  async function submit() {
    onBusy(true);
    try {
      if (!agent) {
        const result = await api.instantiateAgentTemplate("visio-expert", {
          locale: "zh",
          name: t("Visio 制图专家"),
        });
        useWorkspace.getState().upsert(result.agent);
        return;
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
      const task = t("请用 Visio 制图，交付可编辑的 .vsdx 和预览图。{0}", prompt.trim());
      chat.setInput(file ? [t("请先阅读附件，再按以下要求处理。保留原件。"), task].join("\n\n") : task);
      const sent = chat.send(file ? [file] : []);
      navigate("/chat");
      if (!(await sent) && !useUi.getState().error && !useChat.getState().interruptedReply)
        useUi.getState().setError(t("未能启动任务，请重试。"));
    } catch (error) {
      useUi.getState().handle(error);
    } finally {
      if (mounted.current) onBusy(false);
    }
  }
  return (
    <Button
      type="primary"
      disabled={disabled || Boolean(agent && !prompt.trim())}
      onClick={() => void submit()}
    >
      {!agent ? t("添加 Visio 专家") : file ? t("提交修改") : t("开始制图")}
    </Button>
  );
}

export function VisioDrawing({
  source,
  agent,
  close,
}: {
  source: Artifact | File;
  agent?: Agent;
  close: () => void;
}) {
  const {t} = usePreferences();
  const [file, setFile] = useState<File>();
  const [pages, setPages] = useState<ReturnType<typeof drawingPages>>();
  const [failed, setFailed] = useState(false);
  const [page, setPage] = useState(0);
  const [zoom, setZoom] = useState(100);
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const name = source instanceof File ? source.name : artifactFilename(source.path);
  useEffect(() => {
    let stale = false;
    async function read() {
      const data =
        source instanceof File
          ? source
          : new File([await fetchArtifactBlob(source.id)], name, {type: "application/vnd.ms-visio.drawing"});
      if (stale) return;
      setFile(data);
      if (data.size > 32 * 1024 * 1024) throw new Error();
      const bytes = await data.arrayBuffer();
      if (!stale) setPages(drawingPages(new Uint8Array(bytes)));
    }
    void read().catch(() => {
      if (!stale) setFailed(true);
    });
    return () => {
      stale = true;
    };
  }, [source, name]);
  const current = pages?.[page];
  const [collapsed, setCollapsed] = useState(false);
  const [previous, setPrevious] = useState<string>();
  const references =
    current?.flow?.nodes.map((n) => ({id: n.id, text: n.text})) ??
    current?.nodes.map((n) => ({id: n.id, text: n.label})) ??
    [];
  const options = references
    .filter((n) => n.text && n.id)
    .map((n) => ({
      value: String(n.id),
      label: t("第 {0} 页 · {1}（ID {2}）", page + 1, n.text, String(n.id)),
    }));
  const suggestions = [
    [LayoutGrid, t("整理布局"), t("对齐节点并均匀分布，消除重叠，保留泳道归属。")],
    [Route, t("优化连线"), t("整理连线路径，减少交叉，错开分支标签和退回线。")],
    [ListChecks, t("检查流程"), t("检查遗漏的分支、断开的连线和无法到达的节点，列出待确认项。")],
    [Palette, t("统一样式"), t("统一字体、形状尺寸和配色，保留原有流程逻辑。")],
  ] as const;
  function append(text: string) {
    setPrevious(prompt);
    setPrompt([prompt.trimEnd(), text].filter(Boolean).join("\n"));
  }

  return (
    <div className="workspace-page word-studio visio-detail">
      <div className="word-studio-row">
        <Button disabled={busy} icon={<ArrowLeft size={16} />} onClick={close}>
          {t("最近图纸")}
        </Button>
        <h2 title={name}>{name}</h2>
        {file && <OfficeExport file={file} name={name} />}
        {!(source instanceof File) && (
          <Button onClick={() => void downloadArtifact(source.id, name).catch(useUi.getState().handle)}>
            {t("下载原件")}
          </Button>
        )}
      </div>
      <div className="visio-columns" data-collapsed={collapsed}>
        <section className="ws-box ws-write">
          <div className="word-studio-row">
            <h3>{t("结构预览")}</h3>
            {collapsed && (
              <Button icon={<PanelRightOpen size={16} />} onClick={() => setCollapsed(false)}>
                {t("展开修改面板")}
              </Button>
            )}
            {pages && (
              <div className="visio-tools">
                {pages.length > 1 && (
                  <span>
                    <Button disabled={!page} onClick={() => setPage(page - 1)}>
                      {t("上一页")}
                    </Button>
                    {page + 1} / {pages.length}
                    <Button disabled={page + 1 === pages.length} onClick={() => setPage(page + 1)}>
                      {t("下一页")}
                    </Button>
                  </span>
                )}
                <span>
                  <Button
                    aria-label={t("缩小画布")}
                    disabled={zoom <= 50}
                    icon={<ZoomOut size={16} />}
                    onClick={() => setZoom(zoom - 25)}
                  />
                  <Button
                    type="text"
                    title={t("适应页面")}
                    aria-label={t("适应页面")}
                    onClick={() => setZoom(100)}
                  >
                    {zoom}%
                  </Button>
                  <Button
                    aria-label={t("放大画布")}
                    disabled={zoom >= 300}
                    icon={<ZoomIn size={16} />}
                    onClick={() => setZoom(zoom + 25)}
                  />
                </span>
              </div>
            )}
          </div>
          {failed || (current && !current.flow && !(current.nodes.length || current.lines.length)) ? (
            <p role="alert">{file ? t("此图纸无法预览，可提交给专家处理。") : t("加载图纸失败")}</p>
          ) : current ? (
            <div className="visio-sheet" key={page}>
              {current.flow ? (
                <VisioFlow flow={current.flow} zoom={zoom} name={name} />
              ) : (
                <svg
                  role="img"
                  aria-label={name}
                  viewBox={current.viewBox}
                  width={`${zoom}%`}
                  height={`${zoom}%`}
                >
                  {current.lines.map((l) => (
                    <line
                      key={l.id}
                      x1={l.x1}
                      y1={l.y1}
                      x2={l.x2}
                      y2={l.y2}
                      stroke="currentColor"
                      strokeWidth=".018"
                    />
                  ))}
                  {current.nodes.map((n) => (
                    <g key={n.id}>
                      <title>{n.label}</title>
                      <rect
                        x={n.x}
                        y={n.y}
                        width={n.width}
                        height={n.height}
                        rx=".05"
                        stroke="var(--accent)"
                        strokeWidth=".016"
                        fill="var(--surface)"
                        fillOpacity={n.label ? ".96" : ".03"}
                      />
                      <text
                        x={n.x + n.width / 2}
                        y={n.y + n.height / 2}
                        textAnchor="middle"
                        dominantBaseline="central"
                        fontSize={Math.min(
                          0.17,
                          n.height * 0.65,
                          (n.width * 0.9) / Math.max(1, n.label.length),
                        )}
                        fill="currentColor"
                      >
                        {n.label}
                      </text>
                    </g>
                  ))}
                </svg>
              )}
            </div>
          ) : (
            t("加载中…")
          )}
          <small>{t("仅示意形状位置和连线，样式及分组请以原图为准。")}</small>
        </section>
        {!collapsed && (
          <section className="ws-box ws-write visio-edit">
            <div className="visio-edit-row">
              <h3>{t("修改图纸")}</h3>
              <Button
                type="text"
                size="small"
                aria-label={t("收起修改面板")}
                title={t("收起修改面板")}
                icon={<PanelRightClose size={17} />}
                onClick={() => setCollapsed(true)}
              />
            </div>
            {current?.flow && (
              <small>
                {t(
                  "{0} 个泳道 · {1} 个节点 · {2} 条连线",
                  current.flow.lanes.length,
                  current.flow.nodes.length,
                  current.flow.edges.length,
                )}
              </small>
            )}
            {options.length > 0 && (
              <div className="visio-field">
                <strong>{t("插入节点引用")}</strong>
                <Select
                  label={t("插入节点引用")}
                  disabled={busy}
                  value=""
                  placeholder={t("选择当前页节点")}
                  options={options}
                  onChange={(id: string) => {
                    const item = options.find((o) => o.value === id);
                    if (item) append(item.label);
                  }}
                />
              </div>
            )}
            <div className="visio-field">
              <strong>{t("快捷修改")}</strong>
              <div className="visio-presets">
                {suggestions.map(([Icon, label, text]) => (
                  <Button
                    key={label}
                    title={text}
                    disabled={busy || prompt.includes(text)}
                    icon={<Icon size={15} />}
                    onClick={() => append(text)}
                  >
                    {label}
                  </Button>
                ))}
              </div>
            </div>
            <div className="visio-edit-row">
              <strong>{t("修改要求")}</strong>
              <div>
                {previous !== undefined && (
                  <Button
                    type="text"
                    size="small"
                    disabled={busy}
                    icon={<Undo2 size={15} />}
                    aria-label={t("撤销输入")}
                    title={t("撤销输入")}
                    onClick={() => {
                      setPrompt(previous);
                      setPrevious(undefined);
                    }}
                  />
                )}
                <Button
                  type="text"
                  size="small"
                  disabled={!prompt || busy}
                  onClick={() => {
                    setPrevious(prompt);
                    setPrompt("");
                  }}
                >
                  {t("清空要求")}
                </Button>
              </div>
            </div>
            <Textarea
              rows={7}
              disabled={busy}
              aria-label={t("修改图纸")}
              placeholder={t("说明要修改的页面、节点或连线")}
              value={prompt}
              onChange={(e) => {
                setPrevious(undefined);
                setPrompt(e.target.value);
              }}
            />
            <small className="visio-note">
              {t("提交时将附上原图，由 {0} 生成修改版。", agent?.name ?? t("Visio 制图专家"))}
            </small>
            <VisioSubmit
              agent={agent}
              file={file}
              prompt={prompt}
              disabled={busy || !file}
              onBusy={setBusy}
            />
          </section>
        )}
      </div>
    </div>
  );
}
