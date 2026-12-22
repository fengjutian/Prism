import {type ReactNode, useEffect, useState} from "react";
import {Alert, Button, Card, Drawer, Select, Spin, Textarea, UnstyledButton} from "@prism/ui";
import {
  ArrowRight,
  ChartNoAxesCombined,
  ChevronRight,
  FileText,
  Images,
  Layers,
  Pencil,
  Presentation,
  type LucideIcon,
} from "lucide-react";
import {useNavigate} from "react-router-dom";
import {AgentAvatar} from "@shared/app/AgentAvatar";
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

type TaskSelection = {kind: "template"; id: string} | {kind: "agent"; id: string};

function budgetItems(template: TaskTemplate): string[] {
  const {searches, images, video_seconds: seconds} = template.budget;
  return [
    searches > 0 ? `搜索 ${searches} 次` : "",
    images > 0 ? `图片 ${images} 张` : "",
    seconds > 0 ? `视频 ${seconds} 秒` : "",
  ].filter((item) => item !== "");
}

function agentMeta(agent: Agent): string[] {
  return [
    agent.model,
    agent.skill_names?.length ? `技能 ${agent.skill_names.length} 项` : "未绑定技能",
    agent.tool_names?.length ? `工具 ${agent.tool_names.length} 项` : "",
  ].filter((item) => item !== "");
}

function CompactTaskCard({
  className,
  icon,
  iconTask,
  iconClass,
  title,
  description,
  meta,
  ariaLabel,
  onOpen,
}: {
  className?: string;
  icon: ReactNode;
  iconTask?: string;
  iconClass?: string;
  title: string;
  description: string;
  meta: string[];
  ariaLabel: string;
  onOpen: () => void;
}) {
  return (
    <Card className={`task-template task-compact${className ? ` ${className}` : ""}`}>
      <div className="task-compact-content">
        <h3>
          <span className={`task-icon${iconClass ? ` ${iconClass}` : ""}`} data-task={iconTask}>
            {icon}
          </span>
          <span className="task-compact-title">{title}</span>
          <ChevronRight size={16} aria-hidden="true" />
        </h3>
        <p>{description}</p>
        {!!meta.length && <div className="task-compact-meta">{meta.join(" · ")}</div>}
      </div>
      <UnstyledButton className="task-compact-hit" aria-label={ariaLabel} onClick={onOpen} />
    </Card>
  );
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
  const [selection, setSelection] = useState<TaskSelection | null>(null);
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

  const selectedTemplate =
    selection?.kind === "template" ? templates.find((item) => item.id === selection.id) : undefined;
  const selectedAgent =
    selection?.kind === "agent" ? agents.find((item) => item.id === selection.id) : undefined;
  const selectedTemplateAgent = selectedTemplate
    ? choices[selectedTemplate.id]
      ? agents.find((item) => item.id === choices[selectedTemplate.id])
      : recommendAgent(selectedTemplate, agents)
    : undefined;
  const selectedTemplatePrompt = selectedTemplate
    ? (drafts[selectedTemplate.id] ?? selectedTemplate.prompt)
    : "";
  const selectedTemplateBudget = selectedTemplate ? budgetItems(selectedTemplate) : [];
  const selectedCheckOriginal = selectedAgent ? agentSelfCheckPrompt(selectedAgent) : "";
  const selectedCheckPrompt = selectedAgent ? (checkDrafts[selectedAgent.id] ?? selectedCheckOriginal) : "";

  return (
    <div className="workspace-page tasks-page">
      <header>
        <h2>任务</h2>
        <p>为每个智能体发起自检，或从模板开始一个通用任务。点击卡片查看详情，在抽屉中开始任务。</p>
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
            {agents.map((agent) => (
              <CompactTaskCard
                key={agent.id}
                className="task-agent-check"
                icon={<AgentAvatar agent={agent} size={32} shape="square" />}
                iconClass="task-avatar"
                title={agent.name}
                description={agent.description || "按当前配置完成一次代表任务，暴露缺失能力或执行问题。"}
                meta={agentMeta(agent)}
                ariaLabel={`打开任务：${agent.name} 自检`}
                onOpen={() => setSelection({kind: "agent", id: agent.id})}
              />
            ))}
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
              return (
                <CompactTaskCard
                  key={template.id}
                  icon={<Icon size={18} aria-hidden="true" />}
                  iconTask={template.id}
                  title={template.title}
                  description={template.description}
                  meta={budgetItems(template)}
                  ariaLabel={`打开任务：${template.title}`}
                  onOpen={() => setSelection({kind: "template", id: template.id})}
                />
              );
            })}
          </div>
        )}
      </section>
      <Drawer
        open={selection !== null}
        title={selectedAgent?.name ?? selectedTemplate?.title ?? "任务详情"}
        width="min(560px, 100vw)"
        onClose={() => setSelection(null)}
      >
        {selectedAgent ? (
          <div className="task-drawer">
            <p>{selectedAgent.description || "按当前配置完成一次代表任务，暴露缺失能力或执行问题。"}</p>
            <TaskContent
              title={`${selectedAgent.name} 自检`}
              prompt={selectedCheckPrompt}
              original={selectedCheckOriginal}
              onChange={(value) => setCheckDrafts((current) => ({...current, [selectedAgent.id]: value}))}
            />
            <div className="task-meta">
              <span>模型</span>
              <span>{selectedAgent.model}</span>
              <span>
                {selectedAgent.skill_names?.length
                  ? `技能 ${selectedAgent.skill_names.length} 项`
                  : "未绑定技能"}
              </span>
              {!!selectedAgent.tool_names?.length && <span>工具 {selectedAgent.tool_names.length} 项</span>}
            </div>
            <Button
              type="primary"
              className="task-start"
              aria-label={`开始：${selectedAgent.name} 自检`}
              disabled={!selectedCheckPrompt.trim()}
              onClick={() => start(selectedAgent, selectedCheckPrompt, `agent-check:${selectedAgent.id}`)}
            >
              开始任务
              <ArrowRight size={16} aria-hidden="true" />
            </Button>
          </div>
        ) : selectedTemplate ? (
          <div className="task-drawer">
            <p>{selectedTemplate.description}</p>
            <TaskContent
              title={selectedTemplate.title}
              prompt={selectedTemplatePrompt}
              original={selectedTemplate.prompt}
              onChange={(value) => setDrafts((current) => ({...current, [selectedTemplate.id]: value}))}
            />
            <div className="task-budget">
              <span>建议预算</span>
              {selectedTemplateBudget.length ? (
                selectedTemplateBudget.map((item) => <span key={item}>{item}</span>)
              ) : (
                <span>无需搜索或生成图像、视频</span>
              )}
            </div>
            <div className="task-assignee">
              <span>执行智能体</span>
              <Select
                label={`${selectedTemplate.title}的执行智能体`}
                options={options}
                value={selectedTemplateAgent?.id ?? ""}
                placeholder={agents.length ? "请选择智能体" : "暂无可用智能体"}
                disabled={!agents.length}
                onChange={(id: string) => setChoices((current) => ({...current, [selectedTemplate.id]: id}))}
              />
            </div>
            <Button
              type="primary"
              className="task-start"
              aria-label={`开始：${selectedTemplate.title}`}
              disabled={!selectedTemplateAgent || !selectedTemplatePrompt.trim()}
              onClick={() =>
                selectedTemplateAgent &&
                start(selectedTemplateAgent, selectedTemplatePrompt, selectedTemplate.id)
              }
            >
              开始任务
              <ArrowRight size={16} aria-hidden="true" />
            </Button>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
