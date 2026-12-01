import {useEffect,useState} from "react";
import {
  Alert, Button, Card, Empty, Select, Switch, Table, Tag, Typography, Upload,
} from "antd";
import type {TableColumnsType, UploadProps} from "antd";
import {UploadOutlined} from "@ant-design/icons";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent,Page,Skill} from "../../types";
import {SkillBindings} from "./SkillBindings";
import "./skills.css";

const MAX_FILE_BYTES=104003;
const PAGE_SIZE=100;

async function loadAll<T>(fetch:(offset:number,limit:number)=>Promise<Page<T>>):Promise<T[]> {
  const items:T[]=[];
  while(true) {
    const page=await fetch(items.length,PAGE_SIZE);
    items.push(...page.items);
    if(!page.items.length || items.length>=page.total) return items;
  }
}

export function SkillsPanel({canManage,canBind,onAgentUpdated,onError}:{
  canManage:boolean;canBind:boolean;onAgentUpdated:(agent:Agent)=>void;onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const [busy,setBusy]=useState(false);
  const [imported,setImported]=useState<Skill|null>(null);
  const [skills,setSkills]=useState<Skill[]>([]);
  const [agents,setAgents]=useState<Agent[]>([]);
  const [agentId,setAgentId]=useState("");
  const [loading,setLoading]=useState(true);
  const selectedAgent=agents.find(agent=>agent.id===agentId);

  useEffect(()=>{
    let stale=false;
    Promise.all([loadAll(api.skills),loadAll(api.agents)]).then(([loadedSkills,loadedAgents])=>{
      if(stale) return;
      setSkills(loadedSkills);
      setAgents(loadedAgents);
    }).catch(error=>{if(!stale) onError(error);})
      .finally(()=>{if(!stale) setLoading(false);});
    return ()=>{stale=true;};
  },[onError]);

  function updateAgent(updated:Agent) {
    setAgents(current=>current.map(agent=>agent.id===updated.id ? updated : agent));
    onAgentUpdated(updated);
  }

  async function toggle(skill:Skill) {
    if(!canManage || busy) return;
    setBusy(true);
    try {
      const updated=await api.setSkillEnabled(skill.id,!skill.enabled);
      setSkills(current=>current.map(item=>item.id===updated.id ? updated : item));
    } catch(error) { onError(error); }
    finally { setBusy(false); }
  }

  async function importFile(file:File) {
    if(!canManage || busy) return;
    if(file.size>MAX_FILE_BYTES) {
      onError(new Error(t("技能文件过大。")));
      return;
    }
    setBusy(true);
    setImported(null);
    try {
      const bytes=await file.arrayBuffer();
      let markdown:string;
      try { markdown=new TextDecoder("utf-8",{fatal:true}).decode(bytes); }
      catch { throw new Error(t("请使用 UTF-8 编码保存技能文件。")); }
      const skill=await api.importSkill(markdown);
      setImported(skill);
      setSkills(current=>[...current,skill].sort((a,b)=>a.name.localeCompare(b.name)));
    } catch(error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  const uploadProps:UploadProps={
    accept:".md,text/markdown",
    multiple:false,
    showUploadList:false,
    disabled:!canManage||busy,
    beforeUpload:(file)=>{
      void importFile(file as File);
      return false;
    },
  };

  const columns:TableColumnsType<Skill>=[
    {title:t("技能"),dataIndex:"name",key:"name",
      render:(_,skill)=><div className="skill-cell">
        <Typography.Text strong>{skill.name}</Typography.Text>
        {skill.description&&<Typography.Text type="secondary">{skill.description}</Typography.Text>}
      </div>},
    {title:t("状态"),dataIndex:"enabled",key:"enabled",width:110,
      render:(enabled:boolean)=>enabled
        ? <Tag color="success">{t("已启用")}</Tag>
        : <Tag>{t("已停用")}</Tag>},
    {title:t("操作"),key:"action",width:110,align:"right",
      render:(_,skill)=><Switch checked={skill.enabled} loading={busy} disabled={!canManage}
        checkedChildren={t("启用")} unCheckedChildren={t("停用")}
        aria-label={t(skill.enabled?"停用技能 {0}":"启用技能 {0}",skill.name)}
        onChange={()=>void toggle(skill)}/>},
  ];

  return <div className="skills-layout">
    <Card size="small" title={t("导入本地技能")}
      extra={!canManage&&<Tag>{t("只读")}</Tag>}>
      {canManage ? <>
        <Typography.Paragraph type="secondary">
          {t("上传 SKILL.md。YAML 文件头提供名称和描述，Markdown 正文成为技能指令。")}
        </Typography.Paragraph>
        <Upload {...uploadProps}>
          <Button icon={<UploadOutlined/>} loading={busy} disabled={!canManage} data-testid="skill-upload">
            {t("选择 Markdown 技能文件")}
          </Button>
        </Upload>
      </> : <Alert type="info" showIcon message={t("导入技能需要管理员权限。")}/>}
      {imported&&<Alert style={{marginTop:12}} type="success" showIcon
        message={t("已导入技能「{0}」。",imported.name)}
        description={imported.description||t("在下方为 Agent 绑定技能。")}/>}
    </Card>

    <Card size="small" title={t("技能列表")}>
      <Table<Skill> rowKey="id" size="small" columns={columns} dataSource={skills}
        loading={loading} pagination={false}
        locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有技能。")}/>}}/>
    </Card>

    <Card size="small" title={t("Agent 技能绑定")}
      extra={<Typography.Text type="secondary">{t("停用技能后，已有绑定会保留，Agent 运行时会跳过该技能。")}</Typography.Text>}>
      <Select id="skill-agent" className="skill-agent-select" placeholder={t("选择 Agent")}
        value={agentId||undefined} onChange={setAgentId} style={{maxWidth:320,width:"100%"}}
        options={agents.map(agent=>({value:agent.id,label:agent.name}))}
        aria-label={t("选择 Agent")}/>
      {selectedAgent
        ? <SkillBindings key={selectedAgent.id} agent={selectedAgent} skills={skills}
          canBind={canBind} onUpdated={updateAgent} onError={onError}/>
        : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("先选择一个 Agent")}/>}
    </Card>
  </div>;
}
