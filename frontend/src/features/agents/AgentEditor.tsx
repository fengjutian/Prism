import {useEffect,useState} from "react";
import {App, AutoComplete, Button, Checkbox, Drawer, Empty, Form, Input, List, Modal, Space, Tag, Typography} from "antd";
import {api} from "../../api";
import type {Agent,AgentVersion,Skill} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

interface Values {
  name:string;
  description?:string;
  model:string;
  system_prompt:string;
  skill_names:string[];
}

const MAX_SKILLS=20;

/** 新建与编辑共用同一个抽屉：创建走 POST /agents，编辑走 PATCH /agents/{id}。 */
export function AgentEditor({agent,open,onClose,onSaved,onError}:{
  agent:Agent|null;open:boolean;onClose:()=>void;
  onSaved:(agent:Agent)=>void;onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const {message}=App.useApp();
  const [form]=Form.useForm<Values>();
  const [saving,setSaving]=useState(false);
  const [models,setModels]=useState<string[]>([]);
  const [loadingModels,setLoadingModels]=useState(false);
  const [skills,setSkills]=useState<Skill[]>([]);
  const [versionsOpen,setVersionsOpen]=useState(false);
  const [versions,setVersions]=useState<AgentVersion[]>([]);
  const [loadingVersions,setLoadingVersions]=useState(false);
  const [label,setLabel]=useState("");
  const [busyVersion,setBusyVersion]=useState<string|null>(null);

  useEffect(()=>{
    if(!open) return;
    form.setFieldsValue({
      name:agent?.name ?? "",
      description:agent?.description ?? "",
      model:agent?.model ?? "",
      system_prompt:agent?.system_prompt ?? "You are a helpful assistant.",
      skill_names:agent?.skill_names ?? [],
    });
  },[agent,open,form]);

  useEffect(()=>{
    if(!open){ setVersionsOpen(false); setVersions([]); setLabel(""); return; }
    let stale=false;
    api.skills(0,200).then((page)=>{ if(!stale) setSkills(page.items); })
      .catch(()=>{ /* 技能列表不可用时仍可保存基础配置 */ });
    return ()=>{ stale=true; };
  },[open]);

  /** 模型目录是可选能力：按需拉取，失败也不阻塞手填模型名。 */
  async function loadModels() {
    setLoadingModels(true);
    try {
      setModels((await api.discoverModels()).models);
    } catch {
      message.warning(t("模型目录不可用，可直接输入模型名。"));
    } finally {
      setLoadingModels(false);
    }
  }

  async function save() {
    const values=await form.validateFields();
    setSaving(true);
    try {
      const payload={name:values.name.trim(),description:values.description?.trim()||null,
        model:values.model.trim(),system_prompt:values.system_prompt,
        skill_names:values.skill_names ?? []};
      const saved=agent
        ? await api.updateAgent(agent.id,{name:payload.name,description:payload.description,
          model:payload.model,system_prompt:payload.system_prompt,skill_names:payload.skill_names})
        : await api.createAgent({...payload,description:payload.description ?? ""});
      message.success(t("Agent 已保存。"));
      onSaved(saved);
      onClose();
    } catch(error) { onError(error); }
    finally { setSaving(false); }
  }

  /** 版本历史按需拉取：列表里不含快照全文，点开详情才取正文。 */
  async function refreshVersions(agentId:string) {
    setLoadingVersions(true);
    try { setVersions(await api.agentVersions(agentId)); }
    catch(error) { onError(error); }
    finally { setLoadingVersions(false); }
  }

  async function openVersions() {
    if(!agent) return;
    setVersionsOpen(true);
    await refreshVersions(agent.id);
  }

  /** 手动存一版：自动版本覆盖「每次保存后」，这里留的是有意识的里程碑。 */
  async function snapshot() {
    if(!agent) return;
    setBusyVersion("__new__");
    try {
      await api.createAgentVersion(agent.id,label.trim()||null);
      setLabel("");
      message.success(t("已存为新版本。"));
      await refreshVersions(agent.id);
    } catch(error) { onError(error); }
    finally { setBusyVersion(null); }
  }

  /** 回滚只改快照里有的字段（名称/描述/系统提示词/模型/技能），工具授权不动。 */
  async function restore(version:AgentVersion) {
    if(!agent) return;
    setBusyVersion(version.id);
    try {
      const result=await api.restoreAgentVersion(agent.id,version.id);
      message.success(t("已回滚到 v{0}。",version.version));
      onSaved(result.agent);
      await refreshVersions(agent.id);
    } catch(error) { onError(error); }
    finally { setBusyVersion(null); }
  }

  return <Drawer title={agent ? t("编辑 Agent") : t("新建 Agent")} open={open} width={560}
    onClose={onClose} destroyOnHidden
    extra={<Space>
      {agent && <Button onClick={()=>void openVersions()}>{t("版本历史")}</Button>}
      <Button onClick={onClose}>{t("取消")}</Button>
      <Button type="primary" loading={saving} onClick={()=>void save()}>{t("保存")}</Button>
    </Space>}>
    <Form form={form} layout="vertical" requiredMark={false}>
      <Form.Item name="name" label={t("名称")} rules={[{required:true,message:t("请填写名称")}]}>
        <Input maxLength={120} placeholder="my-agent"/>
      </Form.Item>
      <Form.Item name="description" label={t("描述")}>
        <Input.TextArea rows={2} maxLength={2000} placeholder={t("描述（可选）")}/>
      </Form.Item>
      <Form.Item name="model" label={t("模型")} rules={[{required:true,message:t("请填写模型名")}]}
        extra={<Typography.Link onClick={()=>void loadModels()}>
          {loadingModels?t("加载中…"):t("从服务加载模型列表")}
        </Typography.Link>}>
        <AutoComplete options={models.map((model)=>({value:model}))}
          placeholder={t("选择模型或直接输入")} filterOption
          allowClear/>
      </Form.Item>
      <Form.Item name="skill_names" label={t("技能绑定")}
        extra={<Typography.Text type="secondary">
          {t("每个 Agent 最多绑定 20 个技能，运行时会追加到系统提示词后面。")}
        </Typography.Text>}
        rules={[{
          validator: (_rule, value: string[] | undefined) => (value?.length ?? 0) > MAX_SKILLS
            ? Promise.reject(new Error(t("每个 Agent 最多绑定 20 个技能。")))
            : Promise.resolve(),
        }]}>
        {skills.length
          ? <Checkbox.Group style={{display:"grid",gap:6}}>
            {skills.map((skill)=><Checkbox key={skill.name} value={skill.name}>
              {skill.name}
              {!skill.enabled&&<Typography.Text type="secondary"> · {t("已停用")}</Typography.Text>}
            </Checkbox>)}
          </Checkbox.Group>
          : <Typography.Text type="secondary">
            {t("还没有技能，可先到「技能」页导入。")}
          </Typography.Text>}
      </Form.Item>
      <Form.Item name="system_prompt" label={t("系统提示词")}
        rules={[{required:true,message:t("请填写系统提示词")}]}
        extra={<Typography.Text type="secondary">
          {t("技能指令会在运行时追加到系统提示词后面，这里只写基础人设与规则。")}
        </Typography.Text>}>
        <Input.TextArea rows={12} maxLength={20000} showCount/>
      </Form.Item>
    </Form>

    <Modal title={t("版本历史")} open={versionsOpen} width={640}
      onCancel={()=>setVersionsOpen(false)} footer={null} destroyOnHidden>
      <Space.Compact style={{width:"100%",marginBottom:12}}>
        <Input value={label} onChange={(event)=>setLabel(event.target.value)}
          placeholder={t("里程碑说明（可选），例如「上线前」")} maxLength={120}/>
        <Button type="primary" loading={busyVersion==="__new__"}
          onClick={()=>void snapshot()}>{t("存一版")}</Button>
      </Space.Compact>
      <Typography.Paragraph type="secondary">
        {t("每次保存后自动存版；回滚只恢复名称、描述、系统提示词、模型与技能绑定，不改工具授权。")}
      </Typography.Paragraph>
      <List
        loading={loadingVersions}
        dataSource={versions}
        locale={{emptyText:<Empty description={t("还没有版本记录。")}/>}}
        renderItem={(item)=><List.Item
          actions={[
            <Button key="restore" size="small" disabled={item.is_current}
              loading={busyVersion===item.id}
              onClick={()=>void restore(item)}>
              {item.is_current?t("当前版本"):t("回滚")}
            </Button>,
          ]}>
          <List.Item.Meta
            title={<Space>
              <span>v{item.version}</span>
              <Tag color={item.source==="manual"?"blue":"default"}>
                {item.source==="manual"?t("手动存档"):t("自动存档")}
              </Tag>
              {item.is_current && <Tag color="green">{t("生效中")}</Tag>}
              {item.label && <Typography.Text>{item.label}</Typography.Text>}
            </Space>}
            description={<Typography.Text type="secondary">
              {new Date(item.created_at).toLocaleString()}
              {item.changed.length>0 && ` · ${t("改动：{0}",item.changed.join(", "))}`}
            </Typography.Text>}
          />
        </List.Item>}
      />
    </Modal>
  </Drawer>;
}
