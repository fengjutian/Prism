import {useEffect, useState} from "react";
import {Alert, Text} from "@prism/ui";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import type {AgentCapabilityReadiness} from "../../../types";

const routes: Record<string, string[]> = {
  "make-deck": ["ppt.create", "office.exec"],
  "write-document": ["word.create", "office.exec"],
  "market-research": ["web_search"],
  "visual-and-video": ["media.generate_image", "video.slideshow"],
};

export function taskRoutes(id: string, prompt: string) {
  if (routes[id]) return routes[id];
  if (!/制作|生成|创建|导出|交付|create|generate/i.test(prompt)) return [];
  if (/PPT|PowerPoint|演示文稿/i.test(prompt)) return routes["make-deck"];
  if (/word|docx/i.test(prompt)) return routes["write-document"];
  if (/excel|xlsx/i.test(prompt)) return ["excel.create", "office.exec"];
  return [];
}

export function TaskPreflight({agentId, taskId, prompt}: {agentId: string; taskId: string; prompt: string}) {
  const {t} = usePreferences();
  const [report, setReport] = useState<AgentCapabilityReadiness | null>();
  useEffect(() => {
    let current = true;
    setReport(undefined);
    void api.agentCapabilityReadiness(agentId).then(
      (value) => {
        if (current) setReport(value);
      },
      () => {
        if (current) setReport(null);
      },
    );
    return () => {
      current = false;
    };
  }, [agentId]);
  const names = taskRoutes(taskId, prompt);
  if (!report)
    return (
      <Text type="secondary">
        {report === null ? t("能力检查失败，发送时会重新校验。") : t("正在检查任务所需工具…")}
      </Text>
    );
  if (!names.length) return null;
  const match = names.find((name) => report.available_tools.includes(name));
  if (!match)
    return (
      <Alert
        type="warning"
        message={t("未发现可用的任务工具：{0}", names.join(" / "))}
        description={t("请检查工具绑定、授权、工作目录和依赖。仍可进入对话修改要求。")}
      />
    );
  return (
    <Text type="secondary">
      {match === names[0] ? t("可用工具：{0}", match) : t("首选工具不可用，可改用 {0}。", match)}
    </Text>
  );
}
