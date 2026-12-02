import {useState} from "react";
import {Alert, Button, Card, Empty, Space, Table, Tag, Typography} from "../shared/ui/kit";
import {DiceAvatar} from "../shared/ui/DiceAvatar";
import type {TableColumnsType} from "../shared/ui/kit";
import {Plus} from "lucide-react";
import {usePreferences} from "../preferences/Preferences";
import {useAuth} from "../stores/auth";
import {useUi} from "../stores/ui";
import {useWorkspace} from "../stores/workspace";
import {AgentEditor} from "../features/agents/AgentEditor";
import {AgentTemplatePicker} from "../features/agents/AgentTemplatePicker";
import {PersonaPicker} from "../features/agents/PersonaPicker";
import type {Agent} from "../types";
import {api} from "../api";

const sampleAgents = [
  {name:"写作助手",description:"起草、润色和整理文档。",system_prompt:"帮助用户起草、润色和整理文档。保留原意，并标明需要用户确认的事实。"},
  {name:"代码审阅助手",description:"审阅代码变更，指出缺陷和测试缺口。",system_prompt:"审阅用户提供的代码，优先指出可验证的缺陷、边界条件和测试缺口。"},
  {name:"会议纪要助手",description:"提炼会议决策和待办事项。",system_prompt:"根据用户提供的会议记录整理决策与待办。缺失的负责人和截止日期标记为待确认。"},
];

export function AgentsPage() {
  const {t}=usePreferences();
  const agents=useWorkspace((state)=>state.agents);
  const loading=useWorkspace((state)=>state.loading);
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
        const agent=await api.createAgent({...sample,model:"gpt-4o-mini"});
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
    {title:t("名称"),dataIndex:"name",key:"name",
      render:(value:string,agent)=><div className="agent-identity">
        {/* seed 用 agent.id 而不是名字：改名后头像不变，用户才认得出是同一个 Agent */}
        <DiceAvatar seed={agent.id} kind="agent" shape="square" size={38}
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
        loading={loading} pagination={false} scroll={{x:760}}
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
