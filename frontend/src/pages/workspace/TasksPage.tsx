import {useEffect, useState} from "react";
import {Alert, Button, Card, Select, Spin, Textarea} from "@prism/ui";
import {
  Activity,
  ArrowRight,
  ChartNoAxesCombined,
  FileText,
  Images,
  Layers,
  Pencil,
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

function capabilityList(label: string, names: string[] | undefined): string {
  const unique = [...new Set((names ?? []).map((name) => name.trim()).filter(Boolean))];
  if (!unique.length) return "";
  const shown = unique.slice(0, 12).join("、");
  return `${label}：${shown}${unique.length > 12 ? ` 等 ${unique.length} 项` : ""}`;
}

/** 生成每个智能体的自检任务：尽量走它自己的快捷提示与绑定能力，产出可定位的失败信息。 */
export function agentSelfCheckPrompt(agent: Agent): string {
  const quick = agent.quick_prompts?.find((item) => item.prompt?.trim())?.prompt.trim();
  const description = agent.description?.trim().replace(/[。.!！?？]+$/, "");
  const capabilities = [
    capabilityList("技能", agent.skill_names),
    capabilityList("工具", agent.tool_names),
  ].filter(Boolean);
  const representative = quick
    ? `请实际执行这个代表任务：${quick}`
    : description
      ? `请围绕「${description}」完成一个最小、可验证的代表任务。`
      : "请用当前配置完成一个最小、可验证的代表任务。";
  return [
    `1. 这是一次智能体自检，不要只给计划。${representative}`,
    capabilities.length
      ? `2. 用你的已绑定能力完成它（${capabilities.join("；")}）。实际调用工具和技能，逐个记录调用结果；缺失或未授权的能力不要假装调用。`
      : "2. 用你当前可用的能力完成它。实际调用工具和技能，逐个记录调用结果；缺失或未授权的能力不要假装调用。",
    "3. 如果遇到缺失技能、工具未授权、凭据缺失、调用报错或结果偏离，记录错误原文和发生环节，不要跳过或伪造结果。",
    "4. 完成后按「已执行 / 未完成或缺失 / 发现的错误 / 结论（通过、部分通过、失败）」四部分汇报。",
  ].join("\n");
}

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

function TaskContent({
  title,
  prompt,
  original,
  onChange,
}: {
  title: string;
  prompt: string;
  original: string;
  onChange: (value: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const lines = prompt.trim().split(/\r?\n/);
  const numbered =
    lines.length > 1 && lines.every((line, index) => line.startsWith(`${String(index + 1)}. `));
  const empty = !prompt.trim();
  return (
    <div className="task-prompt">
      <div className="task-prompt-header">
        <h4>任务内容</h4>
        {prompt !== original && (
          <Button
            type="link"
            size="small"
            aria-label={`恢复模板：${title}`}
            onClick={() => onChange(original)}
          >
            恢复模板
          </Button>
        )}
        <Button
          type="link"
          size="small"
          disabled={editing && empty}
          icon={editing ? undefined : <Pencil size={13} aria-hidden="true" />}
          aria-label={(editing ? "完成编辑：" : "编辑任务内容：") + title}
          onClick={() => setEditing(!editing)}
        >
          {editing ? "完成" : "编辑"}
        </Button>
      </div>
      {editing ? (
        <>
          <Textarea
            rows={9}
            aria-label={`${title}的任务内容`}
            value={prompt}
            onChange={(event) => onChange(event.target.value)}
          />
          {empty && <p role="alert">请填写任务内容或恢复模板。</p>}
        </>
      ) : numbered ? (
        <ol>
          {lines.map((line) => (
            <li key={line}>{line.slice(line.indexOf(". ") + 2)}</li>
          ))}
        </ol>
      ) : (
        <p>{prompt}</p>
      )}
    </div>
  );
}

export function TasksPage() {
  const navigate = useNavigate();
  const agents = useWorkspace((state) => state.agents);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [checkDrafts, setCheckDrafts] = useState<Record<string, string>>({});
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

  const start = (agent: Agent, prompt: string, taskId: string) => {
    useWorkspace.getState().setActive(agent.id);
    useChat.getState().setPendingPrompt(prompt);
    useChat.getState().setPendingTaskId(taskId);
    navigate("/chat");
  };

  return (
    <div className="workspace-page tasks-page">
      <header>
        <h2>任务</h2>
        <p>为每个智能体发起自检，或从模板开始一个通用任务。点击「开始任务」后，在对话框确认并发送。</p>
      </header>
      <section className="task-section" aria-labelledby="agent-checks-title">
        <div className="task-section-head">
          <h2 id="agent-checks-title">智能体自检</h2>
          <p>
            每个智能体一张自检任务卡：任务按它的技能和快捷提示生成，用于暴露配置缺失、工具调用失败或回答偏离。
          </p>
        </div>
        {agents.length ? (
          <div className="task-grid">
            {agents.map((agent) => {
              const original = agentSelfCheckPrompt(agent);
              const prompt = checkDrafts[agent.id] ?? original;
              const title = `${agent.name} 自检`;
              return (
                <Card key={agent.id} className="task-template task-agent-check">
                  <h3>
                    <span className="task-icon task-check-icon">
                      <Activity size={21} aria-hidden="true" />
                    </span>
                    {agent.name}
                  </h3>
                  <p>{agent.description || "按当前配置完成一次代表任务，暴露缺失能力或执行问题。"}</p>
                  <TaskContent
                    title={title}
                    prompt={prompt}
                    original={original}
                    onChange={(value) => setCheckDrafts((current) => ({...current, [agent.id]: value}))}
                  />
                  <div className="task-meta">
                    <span>模型</span>
                    <span>{agent.model}</span>
                    <span>
                      {agent.skill_names?.length ? `技能 ${agent.skill_names.length} 项` : "未绑定技能"}
                    </span>
                    {!!agent.tool_names?.length && <span>工具 {agent.tool_names.length} 项</span>}
                  </div>
                  <Button
                    type="primary"
                    className="task-start"
                    aria-label={`开始：${title}`}
                    disabled={!prompt.trim()}
                    onClick={() => start(agent, prompt, `agent-check:${agent.id}`)}
                  >
                    开始任务
                    <ArrowRight size={16} aria-hidden="true" />
                  </Button>
                </Card>
              );
            })}
          </div>
        ) : (
          <p>暂无可用智能体。</p>
        )}
      </section>
      <section className="task-section" aria-labelledby="task-templates-title">
        <div className="task-section-head">
          <h2 id="task-templates-title">通用任务模板</h2>
          <p>编辑任务内容，选择执行智能体。点击「开始任务」后，在对话框确认并发送。</p>
        </div>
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
              const prompt = drafts[template.id] ?? template.prompt;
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
                  <TaskContent
                    title={template.title}
                    prompt={prompt}
                    original={template.prompt}
                    onChange={(value) => setDrafts((current) => ({...current, [template.id]: value}))}
                  />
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
                    disabled={!agent || !prompt.trim()}
                    onClick={() => agent && start(agent, prompt, template.id)}
                  >
                    开始任务
                    <ArrowRight size={16} aria-hidden="true" />
                  </Button>
                </Card>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
