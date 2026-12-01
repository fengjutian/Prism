import {useEffect,useState} from "react";
import {App, AutoComplete, Button, Drawer, Form, Input, Space, Typography} from "antd";
import {api} from "../../api";
import type {Agent} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

interface Values {
  name:string;
  description?:string;
  model:string;
  system_prompt:string;
}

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

  useEffect(()=>{
    if(!open) return;
    form.setFieldsValue({
      name:agent?.name ?? "",
      description:agent?.description ?? "",
      model:agent?.model ?? "",
      system_prompt:agent?.system_prompt ?? "You are a helpful assistant.",
    });
  },[agent,open,form]);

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
        model:values.model.trim(),system_prompt:values.system_prompt};
      const saved=agent
        ? await api.updateAgent(agent.id,{name:payload.name,description:payload.description,
          model:payload.model,system_prompt:payload.system_prompt})
        : await api.createAgent({...payload,description:payload.description ?? ""});
      message.success(t("Agent 已保存。"));
      onSaved(saved);
      onClose();
    } catch(error) { onError(error); }
    finally { setSaving(false); }
  }

  return <Drawer title={agent ? t("编辑 Agent") : t("新建 Agent")} open={open} width={560}
    onClose={onClose} destroyOnHidden
    extra={<Space>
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
      <Form.Item name="system_prompt" label={t("系统提示词")}
        rules={[{required:true,message:t("请填写系统提示词")}]}
        extra={<Typography.Text type="secondary">
          {t("技能指令会在运行时追加到系统提示词后面，这里只写基础人设与规则。")}
        </Typography.Text>}>
        <Input.TextArea rows={12} maxLength={20000} showCount/>
      </Form.Item>
    </Form>
  </Drawer>;
}
