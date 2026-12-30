import {tr, type Translate} from "../../preferences/translator";

export type Dimension = "goal" | "audience" | "input" | "method" | "output" | "acceptance" | "exceptions";
export type Suggestion = {id: Dimension; label: string; text: string};
export interface PromptContext {
  title?: string;
  agent?: string;
  hasAttachments?: boolean;
  translate?: Translate;
  // Only added content is budgeted. Never truncate the source.
  maxAddedChars?: number;
}

const profiles = [
  {
    id: "weekly",
    matches: /周报|weekly (?:report|update)/i,
    describe: (t: Translate) => ({
      label: t("周报"),
      method: t("将本周交付、尚未完成的事项、需要协调的问题和下周计划分开，注明每项工作的负责人和期限。"),
      acceptance: t("核对目标与实际结果的差距，区分开发完成、验收通过和正式上线，给每项进度附上依据。"),
    }),
  },
  {
    id: "minutes",
    matches: /会议纪要|行动清单|会议记录|meeting (?:notes|minutes)/i,
    describe: (t: Translate) => ({
      label: t("会议纪要"),
      method: t("按议题整理已决定、待确认与被否决的事项，为每个待办记录责任人、截止时间及前置条件。"),
      acceptance: t("逐项回查原始发言，确认提议没有被写成决议，未明确的责任人和日期保持待确认。"),
    }),
  },
  {
    id: "bid",
    matches: /投标|招标|招采|\btender\b|\bbid proposal\b/i,
    describe: (t: Translate) => ({
      label: t("投标响应"),
      method: t("按招标条款逐项写明响应、实施方式、证明材料和偏离情况。将资格、技术、商务与报价分开。"),
      acceptance: t("复算数量、单价、税费和总价，核对限价、工期与强制条款。没有证明材料的项目列为待举证。"),
    }),
  },
  {
    id: "contract",
    matches: /合同|协议草案|contract|agreement review/i,
    describe: (t: Translate) => ({
      label: t("合同审阅"),
      method: t("按条款梳理各方义务、触发条件、履行期限和证明文件，单列仍需双方协商的内容。"),
      acceptance: t("交叉核对正文与附件中的主体、金额、日期、定义和引用编号，列出需人工确认的差异。"),
    }),
  },
  {
    id: "slides",
    matches: /PPT|幻灯片|演示文稿|季度汇报|入职演示|PowerPoint|slide deck/i,
    describe: (t: Translate) => ({
      label: t("演示汇报"),
      method: t("按听众需要做出的决定安排叙事顺序，逐页写出一个结论、支撑材料、配图意图和讲稿过渡。"),
      acceptance: t("核对逐页时长与总时长、图表来源和单位，检查标题溢出、文字遮挡和投影可读性。"),
    }),
  },
  {
    id: "flow",
    matches: /Visio|流程图|泳道图|审批流程|flowchart|swimlane/i,
    describe: (t: Translate) => ({
      label: t("流程制图"),
      method: t("按角色划分泳道，标明起止节点、判断条件、交接信息和退回路径。每条分支都写清下一步去向。"),
      acceptance: t("用正常通过、临界条件和退回重试各走查一次，核对分支标签、连线方向、孤立节点与最终状态。"),
    }),
  },
  {
    id: "research",
    matches:
      /调研|研究报告|数据分析|经营|市场|趋势|问卷|销售|成本|试卖|研究结论|research|market analysis|data analysis/i,
    describe: (t: Translate) => ({
      label: t("研究与分析"),
      method: t("先统一时间窗口、样本和计算口径。用一个可复算的例子说明主要发现，再对照一种可能的相反解释。"),
      acceptance: t(
        "逐项核实关键数字的来源、日期、分母和单位，区分观测事实、推断与估算，说明证据的适用范围。",
      ),
    }),
  },
  {
    id: "document",
    matches: /\bword\b|docx|文档|公文|报告|通知稿|document|memo/i,
    describe: (t: Translate) => ({
      label: t("文档写作"),
      method: t("先安排读者最需要的结论，再组织依据和行动建议。给关键章节设置清晰标题，把长明细放入附件。"),
      acceptance: t("核对关键事实、数字、图表与正文是否一致。检查标题层级和分页，说明尚未核实的版面问题。"),
    }),
  },
  {
    id: "story",
    matches: /小说|悬疑|末日|故事|史料|校阅|夜市|时间线|战局|fiction|short story/i,
    describe: (t: Translate) => ({
      label: t("创作与校阅"),
      method: t("限定叙述视角，明确人物当下的目标与阻力。用动作、对白和选择推动转折，保留原有语气。"),
      acceptance: t("核对时间、距离、人物知道的信息和因果关系。检查伏笔能否回收，人物行为是否符合此前动机。"),
    }),
  },
  {
    id: "language",
    matches: /英语|英文|翻译|单词|语法|译文|translate|translation|grammar/i,
    describe: (t: Translate) => ({
      label: t("语言与翻译"),
      method: t("按使用对象和场合选择语域，区分字面含义与真实意图，优先使用目标语言的自然表达。"),
      acceptance: t("逐句核对专有名词、数字、否定、条件和承诺力度，确保没有遗漏原文信息或擅自增加含义。"),
    }),
  },
  {
    id: "people",
    matches: /心理|沉默|沟通|社交|人类学|人际|psycholog|interpersonal/i,
    describe: (t: Translate) => ({
      label: t("沟通与观察"),
      method: t("按时间还原可观察的行为，区分当事人的原话和旁观者的理解，用开放式问题澄清不确定之处。"),
      acceptance: t("检查每个判断是否有具体线索支持，考虑另一种可能的解释，避免根据单次事件给人贴标签。"),
    }),
  },
  {
    id: "ui",
    matches: /界面|交互|页面|网站|前端|website|frontend|interface design/i,
    describe: (t: Translate) => ({
      label: t("界面与交互"),
      method: t("按用户进入、操作和恢复的顺序描述交互，写清状态变化、关键文案以及加载、空白和出错时的行为。"),
      acceptance: t("分别验证窄屏、键盘操作和长文本，列出可复现的步骤、预期界面与仍依赖真实接口的部分。"),
    }),
  },
  {
    id: "ops",
    matches: /运维|排障|故障|延迟|性能|K8s|压测|变慢|outage|latency|troubleshoot/i,
    describe: (t: Translate) => ({
      label: t("运行排查"),
      method: t(
        "按时间对齐用户现象、监控信号和最近变更。按可能性与影响排列假设，对每项列出只读核查步骤和反证。",
      ),
      acceptance: t("以正常时段为基线定义恢复条件和观察窗口，标明仍缺少的证据以及需要升级处理的情况。"),
    }),
  },
  {
    id: "engineering",
    matches:
      /架构|测试|开发|接口|API|数据模型|代码|Android|桌面|鉴权|部署|实现|修复|软件|技术|debug|test plan|implement|architecture/i,
    describe: (t: Translate) => ({
      label: t("工程与测试"),
      method: t(
        "从一条实际输入追踪主要处理步骤和状态变化。标出依赖、权限边界与中断后的恢复方式，说明关键取舍。",
      ),
      acceptance: t(
        "覆盖正常、边界和失败恢复三类用例，逐项列准备条件、操作和预期结果，区分已实测与待验证内容。",
      ),
    }),
  },
  {
    id: "planning",
    matches: /计划|方案|项目|迭代|试点|拆解|project|roadmap|rollout/i,
    describe: (t: Translate) => ({
      label: t("项目规划"),
      method: t("按截止日期倒排里程碑，列出负责人、前置依赖、产出和最迟决策点，指出可并行与必须串行的工作。"),
      acceptance: t("为每个里程碑指定可观察的完成信号和评审人，说明资源不足或延期时应保留的范围和停止条件。"),
    }),
  },
  {
    id: "general",
    matches: /(?:)/,
    describe: (t: Translate) => ({
      label: t("通用任务"),
      method: t("从材料中选一个具体例子说明关键步骤和取舍，再把同样的方法应用到完整任务。"),
      acceptance: t("逐项对照原始要求检查结果，指出一项容易遗漏的边界情况，明确哪些结论仍需人工核实。"),
    }),
  },
] as const;

const signals: Record<Dimension, RegExp> = {
  goal: /目标|目的是|希望|需要解决|用于|为了|请.{0,12}(?:做|写|生成|设计|整理|制作|分析|改|排查|给出|实现|比较|检查|总结|评估)|撰写|起草|帮我|\b(?:goal|objective|create|write|design|analy[sz]e|prepare|review|implement|summari[sz]e)\b/i,
  audience:
    /读者|受众|听众|使用者|对象[为是]|场景|面向|给.{1,16}(?:看|使用|汇报|审阅)|为.{1,12}(?:客户|主管|领导|学生|团队|员工|管理层|决策者)|\b(?:audience|stakeholders|readers|for (?:the |my )?(?:users|customers|students|managers|executives|staff|team))\b/i,
  input:
    /附件|原文|原稿|上传|材料|资料|根据|依据|数据来源|输入[：:]|以下|如下|模拟数据|\d+(?:[.,]\d+)?\s*(?:万?元|人|单|份|次|%)|https?:\/\/|\b(?:attached|attachment|provided|input|source data|based on|using the)\b/i,
  method:
    /步骤|流程如下|先.{2,60}(?:再|然后)|分别|逐[页项条章段]|按.{1,25}(?:组织|列出|分析|拆分|分组|计算)|对比|比较|分阶段|\b(?:steps?|first|then|compare|workflow|method)\b/i,
  output:
    /格式|交付|输出|正文|列表|清单|表格|文档|报告|周报|邮件|纪要|故事|图表|流程图|演示稿|幻灯片|PPT|Word|Visio|docx|xlsx|vsdx|pdf|markdown|JSON|CSV|\d+\s*(?:页|字|段|行)|\b(?:format|deliverable|table|report|summary|slides?|diagram|email)\b/i,
  acceptance:
    /验收|验证|检查|核对|校验|准确率|通过标准|成功标准|完成标准|判定|复核|测试用例|不得超过|\b(?:acceptance|verify|validate|check|criteria|test cases?)\b/i,
  exceptions:
    /缺少|缺失|不足时|冲突|待确认|待补充|不确定|异常|失败|错误处理|回退|未提供|不编造|不虚构|\b(?:missing|unknown|conflict|failure|fallback|exceptions?|unavailable|if unclear)\b/i,
};

export function protectsOriginal(source: string) {
  return /^\s*(?:\/|\x60\x60\x60|\{|\[\s*\{)|仅(?:需|限|输出|返回|提供|保留|翻译|回复|给)|只(?:要|需|允许|输出|返回|给|写|翻译|回复|改|做|看|提供|列|生成|保留)|严格(?:按|遵守)|原样|逐字(?:输出|返回|保留|照抄)|一字不改|(?:不要|禁止|无需)(?:表格|生成文件|附件|追加入参|补充|扩写|添加|解释|改写)|(?:不超过|至多|限|最多)\s*[一二三四五六七八九十百千\d]+\s*(?:字|句|词|行|段)|\b(?:only|exactly|verbatim|no (?:tables?|files?|extra)|do not (?:add|change|expand)|at most \d+ words)\b/i.test(
    source,
  );
}

function deliverable(id: string, t: Translate) {
  switch (id) {
    case "weekly":
    case "minutes":
    case "document":
    case "bid":
    case "contract":
      return t("交付可编辑的 Word 文档（.docx），使用原生标题、段落和表格，保留原始文件。");
    case "slides":
      return t("交付可编辑的 .pptx 文件，每页附讲稿，注明图表数据的来源和统计范围。");
    case "flow":
      return t("交付可编辑的 .vsdx 文件，并提供预览图，保留原生形状和连接线。");
    case "engineering":
    case "ops":
    case "ui":
      return t("以可复现的步骤、预期结果和验证记录交付，明确哪些操作还没有执行。");
    case "research":
      return t("交付一页决策摘要、分析正文和可追溯的证据清单。");
    case "story":
      return t("先交付完整正文，保留人物口吻与叙述节奏。");
    default:
      return t("交付一份可以直接使用的完整成果，按重要性组织内容，便于接手人快速找到关键结论和行动项。");
  }
}

export function analyzePrompt(source: string, context: PromptContext = {}) {
  const t = context.translate ?? tr;
  // Prefer the task over an agent's specialty. For example, a PPT expert can be asked to translate.
  const match = (value: string) =>
    profiles.find((profile) => profile.id !== "general" && profile.matches.test(value));
  const titleProfile = match(context.title ?? "");
  const profile =
    (titleProfile?.id === "document" ? match(source) : titleProfile) ??
    titleProfile ??
    match(source) ??
    match(context.agent ?? "") ??
    profiles[profiles.length - 1];
  const domain = profile.describe(t);
  const rules: Suggestion[] = [
    {
      id: "goal",
      label: t("任务目标"),
      text: t("先明确需要解决的问题、期望产生的变化，以及本次不在范围内的工作。"),
    },
    {
      id: "audience",
      label: t("受众与场景"),
      text: t("结合实际使用者和使用场合决定内容深度，优先说明对方需要理解的信息和下一步行动。"),
    },
    {
      id: "input",
      label: t("输入材料"),
      text: t("优先使用我提供的资料和对话中的已知事实，标明关键依据的出处，示例与真实数据分开。"),
    },
    {id: "method", label: t("执行方法"), text: domain.method},
    {id: "output", label: t("交付形式"), text: deliverable(profile.id, t)},
    {id: "acceptance", label: t("验收标准"), text: domain.acceptance},
    {
      id: "exceptions",
      label: t("缺失与异常"),
      text: /不要追问|不用问|无需确认|别问|do not ask|without asking/i.test(source)
        ? t("缺失内容保留待确认标记；不擅自填入人名、数字、来源或结论。")
        : t(
            "如果缺少会改变结果的关键信息，请先向我确认。其余缺项明确标注，材料有冲突时列出差异，不自行编造。",
          ),
    },
  ];
  const locked = protectsOriginal(source);
  const covered: Suggestion[] = [];
  const suggestions: Suggestion[] = [];
  for (const rule of rules) {
    if (
      signals[rule.id].test(source) ||
      source.includes(rule.text) ||
      ((rule.id === "method" || rule.id === "acceptance") &&
        profiles.some((profile) =>
          source.includes(profile.describe(t)[rule.id === "method" ? "method" : "acceptance"]),
        )) ||
      (rule.id === "output" && profiles.some((profile) => source.includes(deliverable(profile.id, t)))) ||
      (rule.id === "input" && context.hasAttachments)
    )
      covered.push(rule);
    else if (!locked && source.trim()) suggestions.push(rule);
  }
  return {domain: domain.label, profile: profile.id, locked, covered, suggestions};
}

export function enhancePrompt(source: string, context: PromptContext = {}, selected?: readonly Dimension[]) {
  const analysis = analyzePrompt(source, context);
  const applied: Dimension[] = [];
  const skipped: Dimension[] = [];
  const lines = source.trim().split(/\r?\n/);
  const numbered = lines.length > 1 && lines.every((line, i) => line.startsWith(`${i + 1}. `));
  let prompt = source;
  for (const rule of analysis.suggestions) {
    if (selected && !selected.includes(rule.id)) continue;
    const extra = numbered ? `\n${lines.length + applied.length + 1}. ${rule.text}` : `\n\n${rule.text}`;
    if (prompt.length - source.length + extra.length > (context.maxAddedChars ?? Infinity)) {
      skipped.push(rule.id);
      continue;
    }
    prompt += extra;
    applied.push(rule.id);
  }
  return {...analysis, prompt, applied, skipped};
}
