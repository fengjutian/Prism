import {useCallback,useEffect,useState} from "react";
import {
  App, Alert, Button, Card, Empty, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent,Team} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

interface TeamForm {
  name:string;
  description?:string;
  supervisor_agent_id:string;
  members:{agent_id:string;role?:string;description?:string}[];
}

/**
 * 团队（多 Agent 协作）。
 *
 * 团队只记录「谁协调 + 谁参与 + 各自擅长什么」，不复制 Agent 配置；
 * 协作运行复用普通会话与子代理，所以这里只负责把消息发给协调者。
 */
export function TeamsPanel({agents,canManage,onError}:{
  agents:Agent[];canManage:boolean;onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const {message}=App.useApp();
  const [items,setItems]=useState<Team[]>([]);
  const [loading,setLoading]=useState(true);
  const [open,setOpen]=useState(false);
  const [editing,setEditing]=useState<Team|null>(null);
  const [saving,setSaving]=useState(false);
  const [runTarget,setRunTarget]=useState<Team|null>(null);
  const [runText,setRunText]=useState("");
  const [running,setRunning]=useState(false);
  const [answer,setAnswer]=useState<string|null>(null);
  const [form]=Form.useForm<TeamForm>();

  const reload=useCallback(async()=>{
    setLoading(true);
    try { setItems(await api.teams()); }
    catch(error) { onError(error); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ void reload(); },[reload]);

  function openCreate() {
    setEditing(null);
    form.setFieldsValue({name:"",description:"",supervisor_agent_id:agents[0]?.id ?? "",members:[]});
    setOpen(true);
  }

  function openEdit(team:Team) {
    setEditing(team);
    form.setFieldsValue({
      name:team.name,
      description:team.description,
      supervisor_agent_id:team.supervisor_agent_id,
      members:team.members.map((member)=>({
        agent_id:member.agent_id,role:member.role,description:member.description,
      })),
    });
    setOpen(true);
  }

  async function save() {
    const values=await form.validateFields();
    setSaving(true);
    try {
      const payload={
        name:values.name.trim(),
        description:values.description?.trim() ?? "",
        supervisor_agent_id:values.supervisor_agent_id,
        members:(values.members ?? []).map((member)=>({
          agent_id:member.agent_id,
          role:member.role?.trim() ?? "",
          description:member.description?.trim() ?? "",
        })),
      };
      if(editing) await api.updateTeam(editing.id,payload);
      else await api.createTeam(payload);
      message.success(t("团队已保存。"));
      setOpen(false);
      await reload();
    } catch(error) { onError(error); }
    finally { setSaving(false); }
  }

  async function remove(team:Team) {
    try {
      await api.deleteTeam(team.id);
      message.success(t("已删除团队 {0}。",team.name));
      await reload();
    } catch(error) { onError(error); }
  }

  async function runTeam() {
    if(!runTarget) return;
    setRunning(true);
    setAnswer(null);
    try {
      const result=await api.runTeam(runTarget.id,runText.trim());
      setAnswer(result.assistant_message.content);
      setRunText("");
      message.success(t("协作运行完成。"));
    } catch(error) { onError(error); }
    finally { setRunning(false); }
  }

  const agentOptions=agents.map((agent)=>({value:agent.id,label:agent.name}));

  const columns:TableColumnsType<Team>=[
    {title:t("名称"),dataIndex:"name",key:"name",
      render:(value:string,team)=><Space direction="vertical" size={0}>
        <b>{value}</b>
        {team.description&&<Typography.Text type="secondary" style={{fontSize:12}}>{team.description}</Typography.Text>}
      </Space>},
    {title:t("协调者"),dataIndex:"supervisor_name",key:"supervisor_name",width:140},
    {title:t("成员"),key:"members",
      render:(_value:unknown,team)=><Space wrap size={4}>
        {team.members.map((member)=><Tag key={member.agent_id}>
          {member.name}{member.role?` · ${member.role}`:""}
        </Tag>)}
      </Space>},
    {title:t("操作"),key:"actions",width:220,
      render:(_value:unknown,team)=><Space>
        <Button size="small" type="primary" disabled={!canManage}
          onClick={()=>{ setRunTarget(team); setAnswer(null); setRunText(""); }}>{t("发起协作")}</Button>
        {canManage&&<Button size="small" onClick={()=>openEdit(team)}>{t("编辑")}</Button>}
        {canManage&&<Popconfirm title={t("删除团队 {0}？",team.name)}
          description={t("历史会话会保留，只是不再注入团队清单。")}
          okText={t("删除")} cancelText={t("取消")} onConfirm={()=>void remove(team)}>
          <Button size="small" danger>{t("删除")}</Button>
        </Popconfirm>}
      </Space>},
  ];

  return <div className="workspace-page">
    <Card size="small" title={t("团队（多 Agent 协作）")}
      extra={canManage
        ? <Button type="primary" onClick={openCreate}>{t("新建团队")}</Button>
        : <Tag>{t("只读")}</Tag>}>
      <Space direction="vertical" size="middle" style={{width:"100%"}}>
        <Alert type="info" showIcon
          message={t("协调者只能把子任务派给团队成员")}
          description={t("协作复用现有子代理：每次派发是一次完整子运行（自己的会话与运行记录）。成员清单会注入协调者的系统提示词，派发边界由服务端强制。")}/>

        <Table<Team> rowKey="id" size="small" loading={loading} columns={columns}
          dataSource={items} pagination={false}
          locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={t("还没有团队。选一个协调者 Agent 和几个成员就能开始。")}/>}}/>
      </Space>
    </Card>

    <Modal title={editing?t("编辑团队"):t("新建团队")} open={open} width={640}
      onCancel={()=>setOpen(false)} onOk={()=>void save()} confirmLoading={saving}
      okText={t("保存")} cancelText={t("取消")} destroyOnHidden>
      <Form form={form} layout="vertical" requiredMark={false}>
        <Form.Item name="name" label={t("名称")} rules={[{required:true,message:t("请填写名称")}]}>
          <Input maxLength={120} placeholder="交付团队"/>
        </Form.Item>
        <Form.Item name="description" label={t("描述")}>
          <Input.TextArea rows={2} maxLength={2000} placeholder={t("这个团队负责什么（可选）")}/>
        </Form.Item>
        <Form.Item name="supervisor_agent_id" label={t("协调者")}
          rules={[{required:true,message:t("请选择协调者")}]}
          extra={t("团队会话就是和它对话；它负责拆任务并通过 spawn_subagent 派活。")}>
          <Select options={agentOptions} placeholder={t("选择 Agent")}/>
        </Form.Item>
        <Form.List name="members">
          {(fields,{add,remove})=><>
            <label className="muted">{t("成员")}</label>
            {fields.map((field)=><Space key={field.key} align="baseline" style={{display:"flex",marginTop:6}}>
              <Form.Item name={[field.name,"agent_id"]} noStyle
                rules={[{required:true,message:t("请选择成员")}]}>
                <Select options={agentOptions} style={{width:180}} placeholder={t("Agent")}/>
              </Form.Item>
              <Form.Item name={[field.name,"role"]} noStyle>
                <Input style={{width:140}} maxLength={120} placeholder={t("角色，例如 写作")}/>
              </Form.Item>
              <Form.Item name={[field.name,"description"]} noStyle>
                <Input style={{width:200}} maxLength={2000} placeholder={t("擅长什么（可选）")}/>
              </Form.Item>
              <Button type="text" danger onClick={()=>remove(field.name)}>{t("移除")}</Button>
            </Space>)}
            <Button type="dashed" block style={{marginTop:8}} onClick={()=>add({agent_id:undefined,role:"",description:""})}>
              {t("添加成员")}
            </Button>
          </>}
        </Form.List>
      </Form>
    </Modal>

    <Modal title={t("与「{0}」协作",runTarget?.name ?? "")} open={!!runTarget}
      onCancel={()=>{ setRunTarget(null); setAnswer(null); }} footer={null} width={680} destroyOnHidden>
      <Typography.Paragraph type="secondary">
        {t("消息发给协调者 {0}；它会把子任务派给团队成员，再把结果整合回来。",runTarget?.supervisor_name ?? "")}
      </Typography.Paragraph>
      <Input.TextArea rows={4} value={runText} onChange={(event)=>setRunText(event.target.value)}
        maxLength={20000} placeholder={t("描述你要完成的任务")}/>
      <Space style={{marginTop:12}}>
        <Button type="primary" loading={running} disabled={!runText.trim()}
          onClick={()=>void runTeam()}>{t("发送")}</Button>
      </Space>
      {answer&&<Card size="small" title={t("协调者回复")} style={{marginTop:12}}>
        <Typography.Paragraph style={{whiteSpace:"pre-wrap",marginBottom:0}}>{answer}</Typography.Paragraph>
      </Card>}
    </Modal>
  </div>;
}
