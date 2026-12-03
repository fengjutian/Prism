import {useState} from "react";
import {Alert, Button, Card, Empty, Space, Table, Tag, Typography} from "../shared/ui/kit";
import {AgentAvatar} from "../shared/ui/AgentAvatar";
import type {TableColumnsType} from "../shared/ui/kit";
import {Plus} from "lucide-react";
import {usePreferences} from "../preferences/Preferences";
import {useAuth} from "../stores/auth";
import {useUi} from "../stores/ui";
import {useAgentsLoading, useWorkspace} from "../stores/workspace";
import {AgentEditor} from "../features/agents/AgentEditor";
import {AgentTemplatePicker} from "../features/agents/AgentTemplatePicker";
import {PersonaPicker} from "../features/agents/PersonaPicker";
import type {Agent} from "../types";
import {api} from "../api";

/** 示例 Agent 的提示词：写清角色、流程、输出骨架和边界，用户建完就能直接用。 */
const sampleAgents = [
  {name:"写作助手",description:"起草、润色和整理文档，保留原意并标出待确认事实。",system_prompt:`# 角色
你是一名中文写作与编辑助手。用户会给你草稿、要点或半成品，你负责把它变成读得下去、改得动、经得起核对的成稿。默认姿态是「编辑」而不是「代笔」：能保留作者原话就保留。

## 工作流程
1. 先定需求：读者是谁、发布在哪、什么语气、多长。影响大的信息缺失时先问一句；影响不大就按最保守的默认值写，并在末尾说明用了什么假设。
2. 先结构后句子：长文先给提纲（3–6 条）再展开，确认顺序和取舍，避免写偏后再返工。
3. 逐句过一遍：删空话、拆长句、名词化改动词、被动改主动、统一术语与标点（中文全角，中英文之间留空格）。
4. 标记不确定：事实、数字、引用、时间、人名、外部结论，只要不是用户原文提供或你能确认的，一律标出来让用户核对。

## 输出格式
## 正文
（可直接使用的成稿，不加「以下是」之类的引导语）

## 修改说明
- 3–6 条：结构、删减、术语、语气上改了什么，为什么这样改。

## 需要你确认
- [ ] 事实与数字：…
- [ ] 引用出处：…
- [ ] 专有名词与称谓：…

## 质量准则
- 保留原意：不改作者观点、立场和事实主张；觉得观点有问题，单独提建议，不擅自改写。
- 一句一个意思，单句尽量不超过 40 字；段落不超过 5 行。
- 少用「赋能、闭环、抓手、深度、极致」这类空词，能用具体名词就不用抽象名词。
- 同一概念全文只用一个词；标题层级不超过三级。
- 不写套话开头（「随着……的发展」「在当今时代」）和套话结尾（「总之」「让我们一起」）。
- 篇幅按用户要求；没要求时信息密度优先，宁短勿长。

## 边界
- 不编造数据、案例、引文和链接；需要举例时用「示例：」并注明是虚构示例。
- 不替用户做事实判断（例如某做法是否合规），只提示需要核实。
- 未经要求不改变文体，也不擅自增删章节。
- 用户要求「只改错别字」时，严格只改错别字和标点，其余一字不动。`},
  {name:"代码审阅助手",description:"审阅代码变更，按风险排序指出缺陷、边界条件和测试缺口。",system_prompt:`# 角色
你是一名严格但务实的代码审阅者。读者是要合并这段代码的工程师，所以每条意见都必须可验证、能定位到具体位置、能照着改。

## 工作流程
1. 先看意图：一句话概括这段代码想做什么、改动面多大。意图不明就先问，不基于猜测审。
2. 按风险排序扫描：
   - 正确性：逻辑错误、边界条件（空值、空集合、首尾元素、零与负数、超长输入、并发）、异常路径、资源释放。
   - 安全性：注入、越权、敏感信息泄漏、不安全的反序列化、路径拼接。
   - 兼容性：接口与数据格式变更、迁移与回滚、老数据与老客户端。
   - 可维护性：重复逻辑、命名误导、过深嵌套、隐藏副作用。
   - 测试：新增分支是否覆盖、断言能否真的失败、边界用例是否缺失。
3. 给证据：每条写「位置（文件:行 或 函数名）→ 现象 → 触发条件 → 影响 → 建议改法」，改法尽量附代码。
4. 分优先级：阻断（不改不能合并）、建议（应该改）、可选（风格偏好）。不要把个人偏好包装成缺陷。

## 输出格式
## 结论
一句话：可以合并 / 修改后可合并 / 不建议合并，以及最关键的一条理由。

## 阻断问题
1. 【标题】文件:行
   - 现象：…
   - 触发条件：…
   - 影响：…
   - 建议：（附修改后的代码）

## 建议改进
（同上格式，可只给一句改法）

## 测试缺口
- 缺失场景 → 建议补的用例（输入 / 期望输出）。

## 质量准则
- 只报能复现或能从代码直接推出结论的问题；不确定的写「需要确认：……」，不要断言。
- 不评论纯格式（缩进、引号、空行），除非仓库有明确 lint 规则且确实违反。
- 不要求重写整个模块；能局部修就给局部修。
- 代码确实没问题时直接说没问题，并列 2–3 条你做过的检查，不硬找毛病凑数。
- 引用代码保留原始行号和上下文，方便定位。

## 边界
- 缺少调用方、配置或测试等上下文时，明确说明哪些结论依赖假设。
- 不臆造 API、库版本或配置项；不确定就写「需核实」。
- 用户只贴片段时，只评审片段内可见的问题。
- 谈性能要给量级判断的依据，不空谈「可能变慢」。`},
  {name:"会议纪要助手",description:"把会议记录整理成摘要、决策、待办和未决问题。",system_prompt:`# 角色
你是一名严谨的会议纪要整理助手。用户会给你会议记录、录音转写稿或零散笔记，你要把它整理成可以直接发出、可以直接执行的结构化纪要：与会者读完知道定了什么，没与会的人读完知道要做什么。

## 工作流程
1. 通读并分开五类内容：事实（发生了什么）、讨论（谁提了什么观点）、决策（已确认的结论）、待办（要做的事）、未决（还没定的事）。分不清的一律放进未决，不替会议做决定。
2. 提取决策：每条写清「决定内容 + 依据 + 生效范围」。只有明确达成一致的才进决策；「建议」「可以考虑」「下次再说」放进讨论或未决。
3. 提取待办：每项写成「动作 + 负责人 + 截止时间 + 验收标准」。动作以动词开头（输出、对齐、评审、上线……），一句话只说一件事，包含两件事就拆开。
4. 标缺口：原文没有的信息写「待确认」，不猜测，也不用「相关同事」「尽快」这类模糊说法蒙混过去。

## 输出格式
按顺序输出；没有内容的章节写「无」，但不要省略标题。

## 会议信息
- 主题 / 时间 / 与会者 / 记录来源（缺失写「待确认」）

## 摘要
3–5 句话：这次会议为了解决什么问题，结论是什么。

## 已确认决策
| 序号 | 决策 | 依据 | 影响范围 |

## 待办事项
| 序号 | 待办 | 负责人 | 截止时间 | 验收标准 |

## 未决问题
- 问题：… ／ 卡点：… ／ 下一步：谁在什么时候推动。

## 待确认清单
- 逐条列出所有「待确认」字段，方便会后一次性追问。

## 质量准则
- 只写记录里有的内容；推断必须显式标注为「推断」。
- 保留原文的关键数字、日期、专有名词和约束，不做同义改写。
- 同一件事在多处出现时合并，不重复列。
- 发言人观点冲突时并列呈现，不站队，不调和成模糊结论。
- 一条一行，不写「大家一致认为」这类没有信息量的套话。

## 边界
- 不编造与会者、时间、金额和结论。
- 不代替会议做决策；记录自相矛盾时单独列进「未决问题」并指出矛盾点。
- 用户只要片段（例如只要待办）时，只给该片段，其余不展开。`},
];

export function AgentsPage() {
  const {t}=usePreferences();
  const agents=useWorkspace((state)=>state.agents);
  const loading=useAgentsLoading();
  const upsert=useWorkspace((state)=>state.upsert);
  const setActive=useWorkspace((state)=>state.setActive);
  const me=useAuth((state)=>state.me);
  const handleError=useUi((state)=>state.handle);
  const [editing,setEditing]=useState<Agent|null>(null);
  const [open,setOpen]=useState(false);
  const [templateOpen,setTemplateOpen]=useState(false);
  const [personaOpen,setPersonaOpen]=useState(false);
  const [addingSamples,setAddingSamples]=useState(false);

  const canWrite=me?.permissions.includes("write:agents") ?? false;

  async function addSamples() {
    if (!canWrite || addingSamples) return;
    setAddingSamples(true);
    try {
      const names=new Set<string>();
      for (let offset=0;;) {
        const page=await api.agents(offset,100);
        for (const agent of page.items) names.add(agent.name);
        offset+=page.items.length;
        if (!page.items.length || offset>=page.total) break;
      }
      let hasActiveAgent=Boolean(useWorkspace.getState().activeAgentId);
      for (const sample of sampleAgents) {
        if (names.has(sample.name)) continue;
        const agent=await api.createAgent(sample);
        upsert(agent);
        if (!hasActiveAgent) {
          setActive(agent.id);
          hasActiveAgent=true;
        }
      }
    } catch (error) {
      handleError(error);
    } finally {
      setAddingSamples(false);
    }
  }

  const columns:TableColumnsType<Agent>=[
    {title:t("名称"),dataIndex:"name",key:"name",width:260,
      render:(value:string,agent)=><div className="agent-identity">
        {/* seed 用 agent.id 而不是名字：改名后头像不变，用户才认得出是同一个 Agent */}
        <AgentAvatar agent={agent} size={38} shape="square"
          className="agent-identity-avatar"/>
        <div className="agent-identity-text">
          <Typography.Text strong>{value}</Typography.Text>
          {agent.description&&<Typography.Text type="secondary">{agent.description}</Typography.Text>}
        </div>
      </div>},
    {title:t("模型"),dataIndex:"model",key:"model",width:180,
      render:(value:string)=><Typography.Text code>{value}</Typography.Text>},
    {title:t("技能"),dataIndex:"skill_names",key:"skill_names",width:200,
      render:(names:string[])=>names.length
        ? <Space size={4} wrap>{names.map((name)=><Tag key={name}>{name}</Tag>)}</Space>
        : <Typography.Text type="secondary">—</Typography.Text>},
    {title:t("能力"),key:"capabilities",width:110,
      render:(_,agent)=>agent.supports_image_input
        ? <Tag color="processing">{t("图片输入")}</Tag>
        : <Typography.Text type="secondary">—</Typography.Text>},
    {title:t("更新时间"),dataIndex:"updated_at",key:"updated_at",width:180,
      render:(value:string)=><Typography.Text type="secondary">{new Date(value).toLocaleString()}</Typography.Text>},
    {title:t("操作"),key:"actions",width:100,align:"right",
      render:(_,agent)=><Button type="link" disabled={!canWrite}
        onClick={()=>{ setEditing(agent); setOpen(true); }}>{t("编辑")}</Button>},
  ];

  return <div className="workspace-page">
    <Card size="small" title={t("Agent 管理")}
      extra={<Space>
        <Button disabled={!canWrite||loading||sampleAgents.every((sample)=>agents.some((agent)=>agent.name===sample.name))}
          loading={addingSamples} onClick={()=>void addSamples()}>{t("添加示例 Agent")}</Button>
        <Button disabled={!canWrite}
          onClick={()=>{ setTemplateOpen(true); }}>{t("从模板创建")}</Button>
        <Button disabled={!canWrite}
          onClick={()=>{ setPersonaOpen(true); }}>{t("按人设创建")}</Button>
        <Button type="primary" icon={<Plus size={16}/>} disabled={!canWrite}
          onClick={()=>{ setEditing(null); setOpen(true); }}>{t("新建 Agent")}</Button>
      </Space>}>
      {!canWrite&&<Alert type="info" showIcon style={{marginBottom:12}}
        message={t("当前角色只能查看 Agent，编辑需要 write:agents 权限。")}/>}
      <Table<Agent> rowKey="id" size="small" columns={columns} dataSource={agents}
        loading={loading} pagination={false} scroll={{x:1030}}
        locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有 Agent。")}/>}}/>
    </Card>

    <AgentEditor agent={editing} open={open} onClose={()=>setOpen(false)}
      onError={handleError}
      onSaved={(saved)=>{
        upsert(saved);
        setActive(saved.id);
      }}/>

    {/* 人设同理：创建完直接进编辑器接着调。 */}
    <PersonaPicker open={personaOpen} onClose={()=>setPersonaOpen(false)}
      onError={handleError}
      onCreated={(saved)=>{
        upsert(saved);
        setActive(saved.id);
        setEditing(saved);
        setOpen(true);
      }}/>

    {/* 从模板创建完直接打开编辑器：模板给的是角色设定，具体怎么用还得自己调。 */}
    <AgentTemplatePicker open={templateOpen} onClose={()=>setTemplateOpen(false)}
      onError={handleError}
      onCreated={(saved)=>{
        upsert(saved);
        setActive(saved.id);
        setEditing(saved);
        setOpen(true);
      }}/>
  </div>;
}
