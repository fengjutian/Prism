import {VisioDrawing, VisioSubmit} from "./VisioDrawing";
import {Button, FilePicker, Input, Modal, Pagination, Textarea} from "@prism/ui";
import {Workflow, Download, FilePlus2, LayoutTemplate} from "lucide-react";
import {useState, useEffect} from "react";
import {useNavigate} from "react-router-dom";
import {api, downloadArtifact} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {artifactFilename} from "../../../shared/artifactMedia";
import {fileSize} from "../../../shared/format";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import {useUi} from "../../../stores/ui";
import type {Artifact} from "../../../types";
import "../word/wordStudio.css";

export default function VisioStudio() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const handle = useUi((s) => s.handle);
  const agents = useWorkspace((s) => s.agents);
  const active = useWorkspace((s) => s.activeAgentId);
  const [source, setSource] = useState<Artifact | File>();
  const [busy, setBusy] = useState(false);
  const expert = agents.find((a) => /visio/i.test(a.name));
  const agent = expert ?? agents.find((a) => a.id === active) ?? agents[0];
  const [drawings, setDrawings] = useState<Artifact[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const [dialog, setDialog] = useState<"templates" | "create" | null>(null);
  const [prompt, setPrompt] = useState("");
  const templates = [
    [t("流程图"), t("绘制采购审批流程，包含提交、审批、驳回修改和归档。")],
    [t("泳道图"), t("按客户、客服、技术支持三条泳道绘制工单处理流程。")],
    [t("系统架构图"), t("绘制由浏览器、网关、应用服务和数据库组成的系统架构图。")],
    [t("组织结构图"), t("绘制总经理下设研发、销售与运营部门的组织结构图。")],
    [t("网络拓扑图"), t("绘制互联网、防火墙、核心交换机与办公终端之间的网络拓扑图。")],
  ] as const;
  useEffect(() => {
    if (status !== "loading") return;
    let stale = false;
    async function load() {
      const files: Artifact[] = [];
      let offset = 0;
      while (!stale) {
        const result = await api.artifacts({filename: ".vsdx", limit: 200, offset});
        if (stale) return;
        files.push(...result.items.filter((a) => /\.vsdx$/i.test(a.path)));
        offset += result.items.length;
        if (!result.items.length || offset >= result.total) break;
      }
      setDrawings(files);
      setStatus("ready");
    }
    void load().catch(() => {
      if (!stale) setStatus("error");
    });
    return () => {
      stale = true;
    };
  }, [status]);
  const filtered = drawings.filter((a) =>
    artifactFilename(a.path).toLowerCase().includes(query.trim().toLowerCase()),
  );
  const items = filtered.slice((page - 1) * size, page * size);
  function start() {
    if (!agent || !prompt.trim()) return;
    useWorkspace.getState().addToDock(agent.id);
    useWorkspace.getState().setActive(agent.id);
    useChat.getState().setPendingTaskId("");
    useChat
      .getState()
      .setPendingPrompt(t("请用 Visio 制图，交付可编辑的 .vsdx 和预览图。{0}", prompt.trim()));
    navigate("/chat");
  }
  if (source) return <VisioDrawing source={source} agent={expert} close={() => setSource(undefined)} />;
  return (
    <div className="workspace-page word-studio ws-home">
      <section className="ws-box ws-recent" aria-busy={status === "loading"}>
        <div className="word-studio-row">
          <h2>{t("最近图纸")}</h2>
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
            <FilePicker
              accept=".vsdx"
              onFiles={(files) => {
                const file = files[0];
                if (!file) return;
                if (!/\.vsdx$/i.test(file.name)) {
                  useUi.getState().setError(t("只支持 VSDX 文件。"));
                  return;
                }
                setSource(file);
              }}
            >
              {t("打开本地图纸")}
            </FilePicker>
            <Button icon={<LayoutTemplate size={16} />} onClick={() => setDialog("templates")}>
              {t("模板中心")}
            </Button>
            <Button type="primary" icon={<FilePlus2 size={16} />} onClick={() => setDialog("create")}>
              {t("新建图纸")}
            </Button>
          </div>
        </div>
        {status === "loading" ? (
          t("加载中…")
        ) : status === "error" ? (
          <div role="alert">
            {t("加载图纸失败")}
            <Button onClick={() => setStatus("loading")}>{t("重试")}</Button>
          </div>
        ) : !items.length ? (
          query.trim() ? (
            t("未找到匹配的图纸")
          ) : (
            t("暂无 Visio 图纸")
          )
        ) : (
          <>
            <div className="ws-documents">
              {items.map((a) => (
                <div key={a.id} className="ws-item">
                  <Workflow size={19} aria-hidden="true" />
                  <div className="ws-doc-info">
                    <strong title={artifactFilename(a.path)}>{artifactFilename(a.path)}</strong>
                    <small>
                      <time dateTime={a.created_at}>{new Date(a.created_at).toLocaleString()}</time>
                      <span>{fileSize(a.size_bytes)}</span>
                    </small>
                  </div>
                  <Button size="small" type="text" onClick={() => setSource(a)}>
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
            <Pagination
              current={page}
              pageSize={size}
              total={filtered.length}
              showTotal={(n) => t("共 {0} 条", n)}
              onChange={(p, n) => {
                setPage(p);
                setSize(n);
              }}
            />
          </>
        )}
      </section>
      <Modal
        open={dialog !== null}
        title={dialog === "templates" ? t("模板中心") : t("新建图纸")}
        onCancel={() => {
          if (!busy) setDialog(null);
        }}
        footer={
          dialog === "create" ? (
            <div className="ws-actions">
              <Button disabled={busy || !agent || !prompt.trim()} onClick={start}>
                {t("在对话中继续")}
              </Button>
              <VisioSubmit agent={expert} prompt={prompt} disabled={busy} onBusy={setBusy} />
            </div>
          ) : null
        }
      >
        {dialog === "templates" ? (
          <div className="ws-write">
            {templates.map(([name, text]) => (
              <Button
                title={text}
                key={name}
                onClick={() => {
                  setPrompt(text);
                  setDialog("create");
                }}
              >
                {name}
              </Button>
            ))}
          </div>
        ) : (
          <>
            <Textarea
              disabled={busy}
              rows={6}
              value={prompt}
              aria-label={t("描述图纸的节点、连线和分支条件")}
              placeholder={t("描述图纸的节点、连线和分支条件")}
              onChange={(e) => setPrompt(e.target.value)}
            />
            {agent ? <p>{agent.name}</p> : <p role="alert">{t("请先添加可用的智能体")}</p>}
          </>
        )}
      </Modal>
    </div>
  );
}
