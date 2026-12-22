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

const sampleTasks: [RegExp, string][] = [
  [/心理学家|心理咨询/, "小林准备了很久，却在会上一直没发言。散会后，他又把建议私发给了同事。他当时可能在想什么？请给出两种可能的解释，再写一句同事可以用来了解他想法的开场白。"],
  [/人类学家/, "社区聚餐时，老住户总坐在一起，新住户往往吃完就走。如果去现场做田野调查，你会关注哪些互动？请列出三个观察重点和两个访谈问题。"],
  [/测试工程师/, "登录连续失败 5 次后，账号会锁定 15 分钟。请写出测试步骤和预期结果，重点检查次数和时间的边界。"],
  [/架构师/, "订单系统在高峰期经常因为发送短信超时而下单失败。请设计一个改进方案，说明如何处理重试和重复通知。"],
  [/前端|全栈/, "搜索框每次输入都会发请求，偶尔会显示上一次搜索的结果。请解释原因，并用 TypeScript 写一个能避免这个问题的示例。"],
  [/运维|性能优化/, "新版本上线后，接口响应时间从 200 毫秒涨到 2 秒，CPU 占用却没变。你会先查什么？请说明每一步看哪些指标，如何判断下一步。"],
  [/小说|写作/, "请用第一人称写一个 300 字左右的悬疑故事开头。城市停电三天后，我收到了一条来自自己手机号码的短信。"],
  [/英语/, "我想用英语请同事把周五的会议改到下周一。请分别写一条聊天消息和一封简短的正式邮件，并解释两种表达的语气差异。"],
  [/分析师|市场调研/, "一家社区咖啡店想推出早餐套餐。请设计一个为期一周的低成本试卖方案，说明要记录哪些数据，以及如何判断是否值得长期推出。"],
];

export function agentSelfCheckPrompt(agent: Agent): string {
  const quick = agent.quick_prompts?.find((item) => item.prompt?.trim())?.prompt.trim();
  if (quick) return quick;

  return sampleTasks.find(([pattern]) => pattern.test(agent.name))?.[1] ??
    "请从你最擅长的领域挑一个初学者常遇到的问题，用一个具体例子演示怎么解决，再指出最容易出错的地方。";
}

function agentConfigKey(agent: Agent): string {
  return JSON.stringify({
    name: agent.name,
    description: agent.description ?? "",
    model: agent.model,
    system_prompt: agent.system_prompt,
    skill_names: agent.skill_names,
    tool_names: agent.tool_names ?? [],
    secret_names: agent.secret_names ?? [],
    quick_prompts: agent.quick_prompts ?? [],
    welcome_message: agent.welcome_message ?? "",
    default_knowledge_base_ids: agent.default_knowledge_base_ids ?? [],
    sensitivity_cap: agent.sensitivity_cap ?? "L4",
    local_directory_access: agent.local_directory_access ?? "deny",
    directory_guard_enabled: agent.directory_guard_enabled ?? false,
    semantic_cache_enabled: agent.semantic_cache_enabled ?? false,
    supports_image_input: agent.supports_image_input,
  });
}

/** 工作区里可能有配置完全相同的重复 Agent；任务页只保留其中一张自检卡。 */
function dedupeAgents(agents: Agent[]): Agent[] {
  const seen = new Set<string>();
  return agents.filter((agent) => {
    const key = agentConfigKey(agent);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** 同名但配置不同的 Agent 仍然分别保留，用短 ID 让它们可以区分。 */
function duplicateNames(agents: Agent[]): Set<string> {
  const seen = new Set<string>();
  const duplicates = new Set<string>();
  for (const agent of agents) {
    if (seen.has(agent.name)) duplicates.add(agent.name);
    else seen.add(agent.name);
  }
  return duplicates;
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
  const storedAgents = useWorkspace((state) => state.agents);
  const agents = dedupeAgents(storedAgents);
  const duplicateAgentNames = duplicateNames(agents);
  const agentLabel = (agent: Agent) =>
    duplicateAgentNames.has(agent.name) ? `${agent.name} · ${agent.id.slice(0, 6)}` : agent.name;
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
            选一个智能体，用示例任务试试它的回答。你也可以把示例改成自己的问题。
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
                title={agentLabel(agent)}
                description={agent.description || "按当前配置完成一次代表任务，暴露缺失能力或执行问题。"}
                meta={agentMeta(agent)}
                ariaLabel={`打开任务：${agentLabel(agent)} 自检`}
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
        title={selectedAgent ? agentLabel(selectedAgent) : (selectedTemplate?.title ?? "任务详情")}
        width="min(560px, 100vw)"
        onClose={() => setSelection(null)}
      >
        {selectedAgent ? (
          <div className="task-drawer">
            <p>{selectedAgent.description || "按当前配置完成一次代表任务，暴露缺失能力或执行问题。"}</p>
            <TaskContent
              title={`${agentLabel(selectedAgent)} 自检`}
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
              aria-label={`开始：${agentLabel(selectedAgent)} 自检`}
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
