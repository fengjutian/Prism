import {Network} from "lucide-react";
import {mindMapExpert, installExpert} from "../mindmap/expert";
import {excelTaskPrompts} from "../excel/excelTaskPrompts";
import {type ReactNode, useEffect, useState} from "react";
import {Alert, Button, Card, Drawer, Select, Spin, Textarea, UnstyledButton} from "@prism/ui";
import {
  ArrowRight,
  ChartNoAxesCombined,
  ChevronRight,
  FileText,
  FileSpreadsheet,
  Images,
  Layers,
  Pencil,
  Presentation,
  type LucideIcon,
} from "lucide-react";
import {useNavigate} from "react-router-dom";
import {AgentAvatar} from "@shared/app/AgentAvatar";
import {api} from "../../../api";
import type {TaskTemplate} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {tr} from "../../../preferences/translator";
import {useChat} from "../../../stores/chat";
import {useUi} from "../../../stores/ui";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent} from "../../../types";
import {taskForAgent} from "./agentTasks";
import {PromptAssistant} from "../../../features/prompt-engine/PromptAssistant";
import {wordTaskPrompts} from "../word/wordTaskPrompts";
import {ExcelAccess} from "../excel/ExcelAccess";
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
        <PromptAssistant source={prompt} title={title} onApply={onChange} />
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
  const {t, language} = usePreferences();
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
            "封面。制作 20 页、30 分钟的企业内部培训《如何用 AI 提高团队办公效率》，面向第一次使用 AI 的同事。标注“海桥零售·模拟案例”，用“客服试点周五能上线吗？”开场。（45 秒）",
          ),
          t(
            "学习目标。培训结束时，每位学员要交一张会议待办表和一段给主管的周报，并说清哪些结论仍需确认。（45 秒）",
          ),
          t(
            "例会现场。周三 16:00，项目经理小林只有半小时准备汇报。展示群聊“周五先给 10 名客服试用”和测试表“退款规则仍有错误”。（90 秒）",
          ),
          t("现场投票。请学员判断“周五试用”是提议还是决定。先收集理由，把答案留到下一页。（90 秒）"),
          t(
            "证据核对。试用只是提议，退款错误有测试记录。用两列区分已知事实和待确认事项，说明谁能批准试用。（60 秒）",
          ),
          t(
            "先脱敏。用虚构工单演示将客户姓名、手机号和订单号替换成占位符。只将必要信息交给获准使用的 AI 工具。（90 秒）",
          ),
          t(
            "原始纪要。展示“小周周四 12:00 前修复退款话术；小陈周四 17:00 前复测；是否试用等主管看完结果再定。”请学员圈出时间和责任人。（90 秒）",
          ),
          t(
            "提示词示范。提供可复制的指令，要求仅依据原文提取事项、负责人、截止时间和状态，缺失信息写“待确认”，不推断进度。（90 秒）",
          ),
          t(
            "练习一。两人一组，把纪要整理为待办表。一人起草，一人对照原文检查，把主管决策的前提单独标出。（180 秒）",
          ),
          t(
            "纪要讲评。展示可编辑参考表，逐项核对小周、小陈和主管的职责。主管审批时间待确认，不能把截止时间当作完成时间。（90 秒）",
          ),
          t(
            "周报素材。周三抽检 120 条回复，102 条通过，12 条退款规则错误，6 条遗漏转人工提示。先核对分类合计，再请学员计算通过率。（90 秒）",
          ),
          t(
            "数据解读。用可编辑条形图展示三类数量，标出通过率 102 ÷ 120 = 85%。说明样本通过率不能代表提效幅度。（90 秒）",
          ),
          t(
            "周报示范。给出可复制的提示词和一段主管可读的周报，写清抽检进度、遗留风险和待决策事项。转人工提示的修复人待确认。（90 秒）",
          ),
          t("错误草稿。展示“全部问题已解决，周五全面上线”。让学员找出哪些词改变了原始信息的含义。（60 秒）"),
          t(
            "练习二。学员独立改写周报，再交换检查数字、时间、试用范围和审批状态。讲稿中给出计时提醒。（180 秒）",
          ),
          t(
            "改稿讲评。并排展示错误句和修订句，区分计划与结果、10 人试用与全面上线。注明复测结果尚未提供。（90 秒）",
          ),
          t(
            "审批流程。用可编辑流程图画出修复、复测、主管审阅和决定是否试用。标明复测不通过时建议退回修复，勿虚构审批结果。（90 秒）",
          ),
          t(
            "课堂测验。请学员判断“通过率为 85%”“问题都已修复”“主管已批准试用”能否写入周报，答案放在下一页。（60 秒）",
          ),
          t(
            "答案与决策。只有第一句有依据。回应开场问题，目前无法确认周五试用，需补齐复测记录、转人工问题处理安排及主管决定。（90 秒）",
          ),
          t(
            "课后行动。用三步收尾，整理脱敏材料、让 AI 起草、负责人核对后发送。请学员选一项本周工作试用。全稿 16:9，每项对应一页，逐页附讲师讲稿和时长，含互动共 1800 秒。不要虚构提效数据。逐页检查排版和数字后交付可编辑 .pptx。（90 秒）",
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
  const wordAgent =
    agents.find((agent) => agent.name === "Word 专家") ??
    agents.find((agent) =>
      ["Word 文档专家", "企业文档专家", "Enterprise Document Writer"].includes(agent.name),
    ) ??
    agents.find(
      (agent) =>
        agent.skill_names?.includes("document-authoring") && agent.skill_names.includes("office-documents"),
    );
  const wordTemplates = wordTaskPrompts(t);
  if (wordAgent) {
    const word = {
      id: `make-word:${wordAgent.id}`,
      agent: wordAgent,
      task: {
        title: t("生成一份 Word 文档"),
        prompt: wordTemplates[0][2],
      },
    };
    recommendations.push(word);
    featured.push(word);
  }
  const excelAgent = agents.find((agent) => ["Excel 专家", "Excel Expert"].includes(agent.name));
  const excelTemplates = excelTaskPrompts(t);
  const excelTitle = t("生成一份 Excel 表格");
  if (excelAgent) {
    const excel = {
      id: `make-excel:${excelAgent.id}`,
      agent: excelAgent,
      task: {title: excelTitle, prompt: excelTemplates[0][2]},
    };
    recommendations.push(excel);
    featured.push(excel);
  }
  const mapAgent = mindMapExpert(agents);
  const mapTask = {
    title: t("生成思维导图"),
    prompt: t(
      "围绕新产品上线，从市场分析、产品设计、研发、运营和风险展开，生成可编辑的 .mindmap.json 思维导图。",
    ),
  };
  if (mapAgent) {
    const map = {id: `make-mindmap:${mapAgent.id}`, agent: mapAgent, task: mapTask};
    recommendations.push(map);
    featured.push(map);
  }
  const remaining = recommendations.filter(
    (item) => !featured.includes(item) && item.agent !== excelAgent && item.agent !== mapAgent,
  );
  const duplicateAgentNames = duplicateNames(agents);
  const agentLabel = (agent: Agent) =>
    duplicateAgentNames.has(agent.name) ? `${agent.name} · ${agent.id.slice(0, 6)}` : agent.name;
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [checkDrafts, setCheckDrafts] = useState<Record<string, string>>({});
  const [wordTemplate, setWordTemplate] = useState("minutes");
  const [collaborate, setCollaborate] = useState(false);
  const [selection, setSelection] = useState<TaskSelection | null>(null);
  const options = agents.map(({id, name}) => ({value: id, label: name}));
  const handleError = useUi((state) => state.handle);
  const [installingMap, setInstallingMap] = useState(false);
  async function openMapTask() {
    if (installingMap || workspaceLoading) return;
    setInstallingMap(true);
    try {
      const agent = await installExpert(language);
      setSelection({kind: "agent", id: `make-mindmap:${agent.id}`});
    } catch (error) {
      handleError(error);
    } finally {
      setInstallingMap(false);
    }
  }
  const [creatingExcel, setCreatingExcel] = useState(false);
  async function createExcelExpert() {
    if (creatingExcel || workspaceLoading || excelAgent) return;
    setCreatingExcel(true);
    try {
      const {agent} = await api.instantiateAgentTemplate("excel-expert", {
        locale: "zh",
        name: "Excel 专家",
      });
      useWorkspace.getState().upsert(agent);
      setSelection({kind: "agent", id: `make-excel:${agent.id}`});
    } catch (error) {
      handleError(error);
    } finally {
      setCreatingExcel(false);
    }
  }
  const [excelTemplate, setExcelTemplate] = useState("sales");
  const [creatingWord, setCreatingWord] = useState(false);
  const workspaceLoading = useWorkspace((state) => state.loading);
  async function createWordExpert() {
    if (creatingWord || workspaceLoading || wordAgent) return;
    setCreatingWord(true);
    try {
      const {agent} = await api.instantiateAgentTemplate("document-writer", {
        locale: "zh",
        name: "Word 专家",
      });
      useWorkspace.getState().upsert(agent);
      setSelection({kind: "agent", id: `make-word:${agent.id}`});
    } catch (error) {
      handleError(error);
    } finally {
      setCreatingWord(false);
    }
  }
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
  const isWord = selectedRecommendation?.id.startsWith("make-word:");
  const isExcel = selectedRecommendation?.id.startsWith("make-excel:");
  const activeTemplates = isExcel ? excelTemplates : wordTemplates;
  const activeKey = isExcel ? excelTemplate : wordTemplate;
  const template = (isExcel || isWord) && activeTemplates.find(([key]) => key === activeKey);
  const draftKey =
    template && template !== activeTemplates[0]
      ? `${selectedRecommendation?.id}:${activeKey}`
      : selectedRecommendation?.id;
  const selectedCheckOriginal = template ? template[2] : (selectedTask?.prompt ?? "");
  const selectedCheckPrompt = selectedRecommendation
    ? (checkDrafts[draftKey ?? selectedRecommendation.id] ?? selectedCheckOriginal)
    : "";
  const collaboration = t(
    "请协调数据分析师核对指标和制作图表、Visio 制图专家绘制流程图、PPT 专家提炼摘要与配图。将核实过的图片和来源插入 Word。缺少专家或资料时说明缺口。",
  );
  const launchPrompt =
    isWord && collaborate ? [selectedCheckPrompt, collaboration].join("\n\n") : selectedCheckPrompt;

  return (
    <div className="workspace-page tasks-page" aria-busy={loading || undefined}>
      <header>
        <h2>{t("任务")}</h2>
        <p>{t("选择任务，按需修改内容，再到对话中确认发送。")}</p>
      </header>
      {[
        {id: "featured-tasks-title", title: t("办公"), items: featured},
        {id: "agent-tasks-title", title: t("推荐任务"), items: remaining},
      ].map(({id: headingId, title, items}) =>
        items.length || headingId === "featured-tasks-title" ? (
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
                            "企业内部培训 · 20 页 · 30 分钟。客服试点周五能上线吗？带学员练习用 AI 整理纪要、写周报并核对事实。",
                          )
                        : task.prompt)
                    }
                    meta={[label]}
                    ariaLabel={t("打开任务：{0}（{1}）", task.title, label)}
                    onOpen={() => setSelection({kind: "agent", id})}
                  />
                );
              })}
              {headingId === "featured-tasks-title" && !wordAgent && (
                <CompactTaskCard
                  className="task-agent task-word-install"
                  icon={<FileText size={20} aria-hidden="true" />}
                  title={t("生成一份 Word 文档")}
                  description={t("制作会议纪要、技术方案和研究报告，交付可编辑的 Word 文件。")}
                  meta={[
                    creatingWord || workspaceLoading ? t("加载中…") : t("点击添加默认专家「Word 专家」"),
                  ]}
                  ariaLabel={t("添加 Word 专家并打开任务")}
                  onOpen={() => void createWordExpert()}
                />
              )}
              {headingId === "featured-tasks-title" && !excelAgent && (
                <CompactTaskCard
                  className="task-agent task-excel-install"
                  icon={<FileSpreadsheet size={20} aria-hidden="true" />}
                  title={excelTitle}
                  description={excelTemplates[0][2]}
                  meta={[
                    creatingExcel || workspaceLoading ? t("加载中…") : t("点击添加默认专家「Excel 专家」"),
                  ]}
                  ariaLabel={t("添加 Excel 专家并打开任务")}
                  onOpen={() => void createExcelExpert()}
                />
              )}
              {headingId === "featured-tasks-title" && !mapAgent && (
                <CompactTaskCard
                  className="task-agent task-mindmap-install"
                  icon={<Network size={20} />}
                  title={mapTask.title}
                  description={mapTask.prompt}
                  meta={[installingMap || workspaceLoading ? t("加载中…") : t("思维导图专家")]}
                  ariaLabel={t("添加思维导图专家并打开任务")}
                  onOpen={() => void openMapTask()}
                />
              )}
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
        {selectedAgent?.tool_scope && isExcel && (
          <ExcelAccess key={selectedAgent.id} agent={selectedAgent} task={excelTemplate} />
        )}
        {selectedAgent?.tool_scope && !isExcel && (
          <TaskPreflight
            key={selectedAgent.id}
            agentId={selectedAgent.id}
            taskId={selectedRecommendation?.id === deckId ? "make-deck" : ""}
            prompt={launchPrompt}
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
            {selectedAgent === mapAgent && (
              <Button onClick={() => navigate("/office/mindmap", {state: {mapPrompt: launchPrompt}})}>
                {t("进入导图工作台")}
              </Button>
            )}
            {selectedRecommendation.id === deckId && (
              <Button onClick={() => navigate("/office/ppt", {state: {pptPrompt: launchPrompt}})}>
                {t("进入 PPT 工作台")}
              </Button>
            )}
            {(isWord || isExcel) && (
              <section>
                {isExcel && (
                  <Button onClick={() => navigate("/office/excel", {state: {excelPrompt: launchPrompt}})}>
                    {t("进入 Excel 工作台")}
                  </Button>
                )}
                {isWord && (
                  <Button onClick={() => navigate("/office/word", {state: {wordPrompt: launchPrompt}})}>
                    {t("进入 Word 工作台")}
                  </Button>
                )}
                <h4>{t("企业模板中心")}</h4>
                <div style={{display: "flex", gap: 8, flexWrap: "wrap"}}>
                  {activeTemplates.map(([key, label]) => (
                    <Button
                      key={key}
                      type={key === activeKey ? "primary" : "default"}
                      aria-pressed={key === activeKey}
                      onClick={() => (isExcel ? setExcelTemplate(key) : setWordTemplate(key))}
                    >
                      {label}
                    </Button>
                  ))}
                </div>
                {isWord && (
                  <div style={{marginTop: 12}}>
                    <Button
                      aria-pressed={collaborate}
                      type={collaborate ? "primary" : "default"}
                      onClick={() => setCollaborate(!collaborate)}
                    >
                      {t("联合数据分析、Visio 和 PPT 专家")}
                    </Button>
                    {collaborate && <p>{collaboration}</p>}
                  </div>
                )}
              </section>
            )}
            <TaskContent
              title={selectedTask.title}
              prompt={selectedCheckPrompt}
              original={selectedCheckOriginal}
              onChange={(value) =>
                setCheckDrafts((current) => ({...current, [draftKey ?? selectedRecommendation.id]: value}))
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
                  launchPrompt,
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
