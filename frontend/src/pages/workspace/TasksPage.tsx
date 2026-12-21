import {useEffect, useState} from "react";
import {Alert, Button, Card, Spin} from "@prism/ui";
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
import "./tasks.css";

const taskIcons: Record<string, LucideIcon> = {
  "write-document": FileText,
  "make-deck": Presentation,
  "visual-and-video": Images,
  "market-research": ChartNoAxesCombined,
};

export function TasksPage() {
  const navigate = useNavigate();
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

  const start = (template: TaskTemplate) => {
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
                <div className="task-budget">
                  <span>建议预算</span>
                  {budget.length ? (
                    budget.map((item) => <span key={item}>{item}</span>)
                  ) : (
                    <span>无需搜索或生成图像、视频</span>
                  )}
                </div>
                <Button aria-label={`开始：${template.title}`} onClick={() => start(template)}>
                  开始任务 <ArrowRight size={15} aria-hidden="true" />
                </Button>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
