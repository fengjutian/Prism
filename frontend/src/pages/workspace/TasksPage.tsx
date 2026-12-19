import {useEffect, useState} from "react";
import {Alert, Button, Card, Spin, Text} from "@prism/ui";
import {useNavigate} from "react-router-dom";
import {api} from "../../api";
import type {TaskTemplate} from "../../api";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";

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
    <div className="workspace-page">
      <Card title="任务">
        <Text type="secondary" style={{display: "block", marginBottom: 12}}>
          选一个任务模板，自动把起始提示带入对话；如需更完整的模板参数，可在对话里继续补充。
        </Text>
        {loading ? (
          <Spin />
        ) : failed ? (
          <Alert type="error" showIcon message="任务模板加载失败，请稍后重试。" />
        ) : (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(250px, 1fr))",
              gap: 12,
            }}
          >
            {templates.map((template) => (
              <Card
                key={template.id}
                size="small"
                title={template.title}
                extra={
                  <Button type="primary" onClick={() => start(template)}>
                    开始
                  </Button>
                }
              >
                <Text>{template.description}</Text>
                <div style={{marginTop: 8}}>
                  <Text type="secondary">
                    建议预算：搜索 {template.budget.searches} 次 / 图片 {template.budget.images} 张 / 视频{" "}
                    {template.budget.video_seconds} 秒
                  </Text>
                </div>
              </Card>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
