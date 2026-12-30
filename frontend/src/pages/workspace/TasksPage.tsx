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
import {usePreferences} from "../../preferences/Preferences";
import {tr} from "../../preferences/translator";
import {useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";
import type {Agent} from "../../types";
import {taskForAgent} from "./agentTasks";
import {TaskPreflight} from "./TaskPreflight";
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

/** 工作区里可能有配置完全相同的重复 Agent；任务页只保留其中一张任务卡。 */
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
    searches > 0 ? tr("搜索 {0} 次", searches) : "",
    images > 0 ? tr("图片 {0} 张", images) : "",
    seconds > 0 ? tr("视频 {0} 秒", seconds) : "",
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
  const {t} = usePreferences();
  const [editing, setEditing] = useState(false);
  const lines = prompt.trim().split(/\r?\n/);
  const numbered =
    lines.length > 1 && lines.every((line, index) => line.startsWith(`${String(index + 1)}. `));
  const empty = !prompt.trim();
  return (
    <div className="task-prompt">
      <div className="task-prompt-header">
        <h4>{t("任务内容")}</h4>
        {prompt !== original && (
          <Button
            type="link"
            size="small"
            aria-label={t("恢复模板：{0}", title)}
            onClick={() => onChange(original)}
          >
            {t("恢复模板")}
          </Button>
        )}
        <Button
          type="link"
          size="small"
          disabled={editing && empty}
          icon={editing ? undefined : <Pencil size={13} aria-hidden="true" />}
          aria-label={editing ? t("完成编辑：{0}", title) : t("编辑任务内容：{0}", title)}
          onClick={() => setEditing(!editing)}
        >
          {editing ? t("完成") : t("编辑")}
        </Button>
      </div>
      {editing ? (
        <>
          <Textarea
            rows={9}
            aria-label={t("{0}的任务内容", title)}
            value={prompt}
            onChange={(event) => onChange(event.target.value)}
          />
          {empty && <p role="alert">{t("请填写任务内容或恢复模板。")}</p>}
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
  const {t} = usePreferences();
  const navigate = useNavigate();
  const storedAgents = useWorkspace((state) => state.agents);
  const agents = dedupeAgents(storedAgents);
  const deckAgent =
    agents.find((agent) => agent.name === "PPT 专家") ??
    agents.find((agent) => ["演示文稿专家", "Presentation Builder"].includes(agent.name)) ??
    agents.find((agent) => agent.skill_names?.includes("deck-authoring"));
  const recommendations = agents.map((agent) => ({id: agent.id, agent, task: taskForAgent(agent)}));
  const deckId = deckAgent ? `make-deck:${deckAgent.id}` : undefined;
  if (deckAgent && deckId) {
    recommendations.unshift({
      id: deckId,
      agent: deckAgent,
      task: {
        title: t("生成一份 PPT"),
        prompt: [
          t(
            "封面。请制作 6 页可编辑 PPT《如何用 AI 提高团队办公效率》，给第一次使用 AI 的同事做 5 分钟培训。用虚构的「海桥零售」客服项目贯穿全稿，在封面标注“模拟案例”，用“周五能上线吗？”开场。",
          ),
          t(
            "例会现场。周三 16:00，项目经理小林要在半小时内向主管汇报。群聊里说“周五先给 10 名客服试用”，测试表里却还有退款问题。展示这两条原始信息，让听众判断哪些是提议，哪些是事实。",
          ),
          t(
            "会议纪要。原始记录：“小周周四 12:00 前修复退款话术；小陈周四 17:00 前复测；是否试用等主管看完结果再定。”并排展示原话和 AI 整理的待办表，列出事项、负责人、截止时间和状态。附可复制的提示词，要求缺失信息写“待确认”。",
          ),
          t(
            "周报草稿。周三抽检 120 条回复，102 条通过，12 条退款规则错误，6 条遗漏转人工提示。用可编辑图表展示分布，算出通过率，并写一段可发给主管的周报，说明进度、风险和待决策事项。转人工提示由谁修复尚未确定，不能把计划写成已完成。",
          ),
          t(
            "人工复核。给出一条错误草稿“全部问题已解决，周五全面上线”，对照原始记录逐处纠正。演示用占位符替换客户姓名、手机号和订单号，再让 AI 处理。提醒听众发送前核对数字、时间和审批状态。",
          ),
          t(
            "行动清单。用三步收尾：整理脱敏材料、让 AI 生成初稿、由负责人核对后发送。回答开场问题，指出还缺哪些证据。全稿采用 16:9，每页附讲稿，合计约 300 秒。不要虚构复测结果或提效数据。逐页检查排版和数字后交付 .pptx 文件。",
          ),
        ]
          .map((line, index) => `${index + 1}. ${line}`)
          .join("\n"),
      },
    });
  }
  const flowchart = recommendations.find(
    ({agent, task}) => task.title === "绘制流程图" && /visio/i.test(agent.name + task.prompt),
  );
  const featured = recommendations.filter((item) => item.id === deckId || item === flowchart);
  const remaining = recommendations.filter((item) => !featured.includes(item));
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
    useWorkspace.getState().addToDock(agent.id);
    useWorkspace.getState().setActive(agent.id);
    useChat.getState().setPendingPrompt(prompt);
    useChat.getState().setPendingTaskId(taskId);
    navigate("/chat");
  };

  const selectedTemplate =
    selection?.kind === "template" ? templates.find((item) => item.id === selection.id) : undefined;
  const selectedRecommendation =
    selection?.kind === "agent" ? recommendations.find((item) => item.id === selection.id) : undefined;
  const selectedAgent = selectedRecommendation?.agent;
  const selectedTemplateAgent = selectedTemplate
    ? choices[selectedTemplate.id]
      ? agents.find((item) => item.id === choices[selectedTemplate.id])
      : recommendAgent(selectedTemplate, agents)
    : undefined;
  const selectedTemplatePrompt = selectedTemplate
    ? (drafts[selectedTemplate.id] ?? selectedTemplate.prompt)
    : "";
  const selectedTemplateBudget = selectedTemplate ? budgetItems(selectedTemplate) : [];
  const selectedTask = selectedRecommendation?.task;
  const selectedCheckOriginal = selectedTask?.prompt ?? "";
  const selectedCheckPrompt = selectedRecommendation
    ? (checkDrafts[selectedRecommendation.id] ?? selectedCheckOriginal)
    : "";

  return (
    <div className="workspace-page tasks-page" aria-busy={loading || undefined}>
      <header>
        <h2>{t("任务")}</h2>
        <p>{t("选择任务，按需修改内容，再到对话中确认发送。")}</p>
      </header>
      {[
        {id: "featured-tasks-title", title: t("精品任务"), items: featured},
        {id: "agent-tasks-title", title: t("推荐任务"), items: remaining},
      ].map(({id: headingId, title, items}) =>
        items.length ? (
          <section key={headingId} className="task-section" aria-labelledby={headingId}>
            <div className="task-section-head">
              <h2 id={headingId}>{title}</h2>
            </div>
            <div className="task-grid">
              {items.map(({id, agent, task}) => {
                const label = agentLabel(agent);
                return (
                  <CompactTaskCard
                    key={id}
                    className="task-agent"
                    icon={<AgentAvatar agent={agent} size={32} shape="square" />}
                    iconClass="task-avatar"
                    title={task.title}
                    description={
                      checkDrafts[id] ??
                      (id === deckId
                        ? t(
                            "客服试点周五能上线吗？用一场项目例会，演示如何让 AI 整理纪要、写周报并识别风险。",
                          )
                        : task.prompt)
                    }
                    meta={[label]}
                    ariaLabel={t("打开任务：{0}（{1}）", task.title, label)}
                    onOpen={() => setSelection({kind: "agent", id})}
                  />
                );
              })}
            </div>
          </section>
        ) : null,
      )}
      {!agents.length && <p>{t("暂无可用智能体。")}</p>}
      <section className="task-section" aria-labelledby="task-templates-title">
        <div className="task-section-head">
          <h2 id="task-templates-title">{t("通用任务模板")}</h2>
          <p>{t("编辑任务内容，选择执行智能体。点击「开始任务」后，在对话框确认并发送。")}</p>
        </div>
        {loading ? (
          <Spin />
        ) : failed ? (
          <Alert type="error" showIcon message={t("任务模板加载失败，请稍后重试。")} />
        ) : !templates.length ? (
          <p>{t("暂无可用的任务模板。")}</p>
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
                  ariaLabel={t("打开任务：{0}", template.title)}
                  onOpen={() => setSelection({kind: "template", id: template.id})}
                />
              );
            })}
          </div>
        )}
      </section>
      <Drawer
        open={selection !== null}
        title={selectedTask?.title ?? selectedTemplate?.title ?? t("任务详情")}
        width="min(560px, 100vw)"
        onClose={() => setSelection(null)}
      >
        {selectedAgent?.tool_scope && (
          <TaskPreflight
            key={selectedAgent.id}
            agentId={selectedAgent.id}
            taskId={selectedRecommendation?.id === deckId ? "make-deck" : ""}
            prompt={selectedCheckPrompt}
          />
        )}
        {selectedTemplateAgent?.tool_scope && selectedTemplate && (
          <TaskPreflight
            key={selectedTemplateAgent.id}
            agentId={selectedTemplateAgent.id}
            taskId={selectedTemplate.id}
            prompt={selectedTemplatePrompt}
          />
        )}
        {selectedAgent && selectedTask && selectedRecommendation ? (
          <div className="task-drawer">
            <p>{t("执行智能体：{0}", agentLabel(selectedAgent))}</p>
            <TaskContent
              title={selectedTask.title}
              prompt={selectedCheckPrompt}
              original={selectedCheckOriginal}
              onChange={(value) =>
                setCheckDrafts((current) => ({...current, [selectedRecommendation.id]: value}))
              }
            />
            <div className="task-meta">
              <span>{t("模型")}</span>
              <span>{selectedAgent.model}</span>
              <span>
                {selectedAgent.skill_names?.length
                  ? t("技能 {0} 项", selectedAgent.skill_names.length)
                  : t("未绑定技能")}
              </span>
              {!!selectedAgent.tool_names?.length && (
                <span>{t("工具 {0} 项", selectedAgent.tool_names.length)}</span>
              )}
            </div>
            <Button
              type="primary"
              className="task-start"
              aria-label={t("开始：{0}", selectedTask.title)}
              disabled={!selectedCheckPrompt.trim()}
              onClick={() =>
                start(
                  selectedAgent,
                  selectedCheckPrompt,
                  selectedRecommendation.id === deckId ? "make-deck" : `agent-task:${selectedAgent.id}`,
                )
              }
            >
              {t("开始任务")}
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
              <span>{t("建议预算")}</span>
              {selectedTemplateBudget.length ? (
                selectedTemplateBudget.map((item) => <span key={item}>{item}</span>)
              ) : (
                <span>{t("无需搜索或生成图像、视频")}</span>
              )}
            </div>
            <div className="task-assignee">
              <span>{t("执行智能体")}</span>
              <Select
                label={t("{0}的执行智能体", selectedTemplate.title)}
                options={options}
                value={selectedTemplateAgent?.id ?? ""}
                placeholder={agents.length ? t("请选择智能体") : t("暂无可用智能体")}
                disabled={!agents.length}
                onChange={(id: string) => setChoices((current) => ({...current, [selectedTemplate.id]: id}))}
              />
            </div>
            <Button
              type="primary"
              className="task-start"
              aria-label={t("开始：{0}", selectedTemplate.title)}
              disabled={!selectedTemplateAgent || !selectedTemplatePrompt.trim()}
              onClick={() =>
                selectedTemplateAgent &&
                start(selectedTemplateAgent, selectedTemplatePrompt, selectedTemplate.id)
              }
            >
              {t("开始任务")}
              <ArrowRight size={16} aria-hidden="true" />
            </Button>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
