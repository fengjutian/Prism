import {Button, Card, Spin, Textarea} from "@prism/ui";
import {useEffect, useState} from "react";
import {useLocation, useNavigate} from "react-router-dom";
import {api, downloadArtifact} from "../../api";
import {RunFilePreview} from "../../features/chat/messages/RunEvidence";
import {usePreferences} from "../../preferences/Preferences";
import {artifactFilename} from "../../shared/artifactMedia";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import type {Artifact} from "../../types";
import "./PPTStudio.css";

export default function PPTStudio() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const location = useLocation();
  const [outline, setOutline] = useState<string>(location.state?.pptPrompt ?? "");
  const slides = outline
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  const agents = useWorkspace((state) => state.agents);
  const loading = useWorkspace((state) => state.loading);
  const expert =
    agents.find((a) => a.name === "PPT 专家") ??
    agents.find((a) => ["演示文稿专家", "Presentation Builder"].includes(a.name)) ??
    agents.find((a) => a.skill_names?.includes("deck-authoring"));
  const handle = useUi((state) => state.handle);
  const [busy, setBusy] = useState(false);
  const [files, setFiles] = useState<Artifact[]>();
  const [preview, setPreview] = useState<Artifact>();
  const [refresh, setRefresh] = useState(true);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!refresh) return;
    let active = true;
    setFailed(false);
    setFiles(undefined);
    api
      .artifacts({limit: 50, offset: 0})
      .then(({items}) => {
        if (active) setFiles(items.filter((item) => /\.pptx$/i.test(item.path)));
      })
      .catch((error) => {
        if (active) {
          setFailed(true);
          handle(error);
        }
      })
      .finally(() => {
        if (active) setRefresh(false);
      });
    return () => {
      active = false;
    };
  }, [handle, refresh]);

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
        .setPendingPrompt(t("按以下大纲生成可编辑的 PPTX，每行一页，保留顺序。\n{0}", slides.join("\n")));
      useChat.getState().setPendingTaskId("make-deck");
      navigate("/chat");
    } catch (error) {
      handle(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-page ppt-studio">
      <div className="ppt-columns">
        <Card title={t("演示大纲")}>
          <p>{t("每行对应一页幻灯片，可填写标题、要点和讲解时间。")}</p>
          <div className="ppt-actions">
            <Button
              disabled={!!outline.trim()}
              onClick={() => setOutline(t("季度结论\n核心指标与目标差距\n原因分析\n下季度行动计划"))}
            >
              {t("经营汇报")}
            </Button>
            <Button
              disabled={!!outline.trim()}
              onClick={() => setOutline(t("项目背景\n用户需求\n解决方案\n里程碑与预算\n待决策事项"))}
            >
              {t("项目提案")}
            </Button>
          </div>
          <Textarea
            rows={13}
            aria-label={t("演示大纲")}
            value={outline}
            onChange={(event) => setOutline(event.target.value)}
          />
          <div className="ppt-actions">
            <Button type="primary" disabled={!slides.length || loading || busy} onClick={start}>
              {expert ? t("在对话中确认生成") : t("创建 PPT 专家并继续")}
            </Button>
          </div>
        </Card>
        <Card title={t("幻灯片预览 · {0} 页", slides.length)}>
          <ol className="ppt-slides">
            {slides.map((line, index) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: Each slot represents a fixed slide number.
              <li key={index}>
                <strong>{String(index + 1).padStart(2, "0")}</strong>
                {line.replace(/^\d+\.\s+/, "")}
              </li>
            ))}
          </ol>
        </Card>
      </div>
      <Card
        title={t("最近的 PPT")}
        extra={
          <Button disabled={refresh} onClick={() => setRefresh(true)}>
            {t("刷新")}
          </Button>
        }
      >
        {failed ? (
          t("加载失败")
        ) : !files ? (
          <Spin />
        ) : files.length === 0 ? (
          t("最近 50 个产物中没有 PPTX 文件。")
        ) : (
          files.map((file) => (
            <div className="ppt-actions" key={file.id}>
              <span>{artifactFilename(file.path)}</span>
              <Button onClick={() => setPreview(file)}>{t("预览")}</Button>
              <Button
                onClick={() => void downloadArtifact(file.id, artifactFilename(file.path)).catch(handle)}
              >
                {t("下载")}
              </Button>
            </div>
          ))
        )}
      </Card>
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
