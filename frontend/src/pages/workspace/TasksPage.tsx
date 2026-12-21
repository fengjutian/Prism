import {useEffect, useState} from "react";
import {Alert, Button, Card, Select, Spin} from "@prism/ui";
import {
  ArrowRight,
  ChartNoAxesCombined,
  FileText,
  Images,
  Layers,
  Presentation,
  type LucideIcon,
} from "lucide-react";
import {useNavigate} from "react-router-dom";
import {api} from "../../api";
import type {TaskTemplate} from "../../api";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import type {Agent} from "../../types";
import "./tasks.css";

const taskIcons: Record<string, LucideIcon> = {
  "write-document": FileText,
  "make-deck": Presentation,
  "visual-and-video": Images,
  "market-research": ChartNoAxesCombined,
};

const taskRoles: Record<string, RegExp> = {
  "write-document": /文档|写作|公文/,
  "make-deck": /PPT|演示文稿|幻灯片/i,
  "visual-and-video": /绘图|制图|图像|视频|视觉设计/,
  "market-research": /市场调研|市场分析|行业研究|商业分析/,
};

function recommendAgent(template: TaskTemplate, agents: Agent[]) {
  const match = taskRoles[template.id];
  const skilled = agents.filter(
    (agent) =>
      template.skills.length > 0 && template.skills.every((skill) => agent.skill_names.includes(skill)),
  );
  return (
    skilled.find((agent) => match?.test(agent.name)) ??
    skilled[0] ??
    agents.find((agent) => match?.test(agent.name)) ??
    agents.find((agent) => /^(通用专家|通用助手|通用智能体)$/.test(agent.name))
  );
}

export function TasksPage() {
  const navigate = useNavigate();
  const agents = useWorkspace((state) => state.agents);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const options = agents.map(({id, name}) => ({value: id, label: name}));
  const handleError = useUi((state) => state.handle);
  const [templates, setTemplates] = useState<TaskTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void api
      .taskTemplates()
      .then((result) => {
        if (!cancelled) setTemplates(result.items);
      })
      .catch((error) => {
        if (cancelled) return;
        setFailed(true);
        handleError(error);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [handleError]);

  const start = (template: TaskTemplate, agent: Agent) => {
    useWorkspace.getState().setActive(agent.id);
    useChat.getState().setPendingPrompt(template.prompt);
    useChat.getState().setPendingTaskId(template.id);
    navigate("/chat");
  };

  return (
    <div className="workspace-page tasks-page">
      <header>
        <h2>选择任务模板</h2>
        <p>选择后会将提示词填入对话框，你可以补充要求再发送。</p>
      </header>
      {loading ? (
        <Spin />
      ) : failed ? (
        <Alert type="error" showIcon message="任务模板加载失败，请稍后重试。" />
      ) : !templates.length ? (
        <p>暂无可用的任务模板。</p>
      ) : (
        <div className="task-grid">
          {templates.map((template) => {
            const Icon = taskIcons[template.id] ?? Layers;
            const selected = choices[template.id];
            const agent = selected
              ? agents.find((item) => item.id === selected)
              : recommendAgent(template, agents);
            const {searches, images, video_seconds: seconds} = template.budget;
            const budget = [
              searches > 0 && `搜索 ${searches} 次`,
              images > 0 && `图片 ${images} 张`,
              seconds > 0 && `视频 ${seconds} 秒`,
            ].filter((item) => item !== false);
            return (
              <Card key={template.id} className="task-template">
                <h3>
                  <span className="task-icon" data-task={template.id}>
                    <Icon size={21} aria-hidden="true" />
                  </span>
                  {template.title}
                </h3>
                <p>{template.description}</p>
                <div className="task-prompt">
                  <h4>任务内容</h4>
                  <p>{template.prompt}</p>
                </div>
                <div className="task-budget">
                  <span>建议预算</span>
                  {budget.length ? (
                    budget.map((item) => <span key={item}>{item}</span>)
                  ) : (
                    <span>无需搜索或生成图像、视频</span>
                  )}
                </div>
                <div className="task-assignee">
                  <span>执行智能体</span>
                  <Select
                    label={`${template.title}的执行智能体`}
                    options={options}
                    value={agent?.id ?? ""}
                    placeholder={agents.length ? "请选择智能体" : "暂无可用智能体"}
                    disabled={!agents.length}
                    onChange={(id: string) => setChoices((current) => ({...current, [template.id]: id}))}
                  />
                </div>
                <Button
                  type="primary"
                  className="task-start"
                  aria-label={`开始：${template.title}`}
                  disabled={!agent}
                  onClick={() => agent && start(template, agent)}
                >
                  开始任务
                  <ArrowRight size={16} aria-hidden="true" />
                </Button>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
