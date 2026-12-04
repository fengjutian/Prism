import {useCallback,useEffect,useState} from "react";
import {
  Alert, App, Button, Card, Empty, Field, Select, Space, Switch, Table, Tag, Typography,
} from "../../shared/ui/kit";
import type {TableColumnsType} from "../../shared/ui/kit";
import {api} from "../../api";
import type {ConfidentialitySettings, EgressDestination, SensitivityLevel, SensitivityLevelInfo} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/** 级别 → 颜色。L3/L4 用告警色：它们在界面上要一眼能看见。 */
export function sensitivityColor(level?:SensitivityLevel):string {
  return level==="L4"?"error":level==="L3"?"warning":level==="L2"?"blue":"default";
}

const SOURCE_LABEL:Record<string,string> = {
  env:"环境变量（优先级最高）",
  tenant:"租户配置",
  default:"默认值",
};

/**
 * 数据分级配置：开关、默认级别、级别定义与外发矩阵。
 *
 * 这里**只读外发矩阵**：它来自进程级环境变量 `DATA_EGRESS_ALLOWLIST`，
 * 决定的是「这台机器能把数据发到哪」，不是某个租户能改的东西。
 * 界面上给出当前生效的规则，避免运维只能靠猜。
 */
export function ConfidentialityPanel({canManage,onError}:{
  canManage:boolean; onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const {message}=App.useApp();
  const [settings,setSettings]=useState<ConfidentialitySettings|null>(null);
  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const [enabled,setEnabled]=useState(false);
  const [defaultLevel,setDefaultLevel]=useState<SensitivityLevel>("L1");

  const reload=useCallback(async()=>{
    setLoading(true);
    try {
      const data=await api.confidentialitySettings();
      setSettings(data);
      setEnabled(data.enabled);
      setDefaultLevel(data.default_sensitivity);
    } catch(error) { onError(error); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ void reload(); },[reload]);

  async function save() {
    if(!canManage) return;
    setSaving(true);
    try {
      const data=await api.updateConfidentialitySettings({
        enabled, default_sensitivity:defaultLevel,
      });
      setSettings(data);
      message.success(t("分级配置已保存，立即生效。"));
    } catch(error) { onError(error); }
    finally { setSaving(false); }
  }

  const levelColumns:TableColumnsType<SensitivityLevelInfo>=[
    {title:t("级别"),dataIndex:"code",key:"code",width:90,
      render:(value:SensitivityLevel)=><Tag color={sensitivityColor(value)}>{value}</Tag>},
    {title:t("名称"),dataIndex:"name",key:"name",width:120},
    {title:t("优先级"),dataIndex:"rank",key:"rank",width:90,
      render:(value:number)=><span className="muted">{value}</span>},
  ];

  const egressColumns:TableColumnsType<EgressDestination>=[
    {title:t("目的地"),dataIndex:"target",key:"target",
      render:(value:string)=><Typography.Text code>{value}</Typography.Text>},
    {title:t("允许的最严级别"),dataIndex:"max_sensitivity",key:"max_sensitivity",width:160,
      render:(value:SensitivityLevel)=><Tag color={sensitivityColor(value)}>{value}</Tag>},
  ];

  return <div className="workspace-page">
    <Alert type="info" showIcon style={{marginBottom:12}}
      message={t("默认关闭。关闭时所有数据按 L1 处理，行为与未引入分级时完全一致；打开后，级别参与外发、授权与审计判定。")}/>

    {settings && (settings.sources["sensitivity_enabled"]==="env"
      || settings.sources["default_sensitivity"]==="env") && <Alert type="warning" showIcon
      style={{marginBottom:12}}
      message={t("有配置被环境变量钉死：环境变量优先级最高，页面上的修改不会生效。请改 .env 后重启。")}/>}

    <Card size="small" title={t("总开关与默认级别")}
      extra={<Button type="primary" loading={saving} disabled={!canManage}
        onClick={()=>void save()}>{t("保存")}</Button>}>
      <div className="ui-dialog-form">
        <Field label={t("启用数据分级")} extra={<small className="muted">
          {t("开启后，未显式打标的资源按下面的默认级别处理（不是「不限制」）。")}</small>}>
          <Space>
            <Switch checked={enabled} disabled={!canManage} onChange={setEnabled}
              checkedChildren={t("开")} unCheckedChildren={t("关")}/>
            <span className="muted">
              {t("生效来源：{0}",SOURCE_LABEL[settings?.sources["sensitivity_enabled"] ?? "default"])}
            </span>
          </Space>
        </Field>
        <Field label={t("默认级别")} extra={<small className="muted">
          {t("没有显式打标的资源按这个级别处理。")}</small>}>
          <Space>
            <Select style={{width:180}} value={defaultLevel} disabled={!canManage}
              onChange={(value)=>setDefaultLevel(value as SensitivityLevel)}
              options={(settings?.levels ?? []).map((item)=>({
                value:item.code, label:`${item.code} · ${item.name}`,
              }))}/>
            <span className="muted">
              {t("生效来源：{0}",SOURCE_LABEL[settings?.sources["default_sensitivity"] ?? "default"])}
            </span>
          </Space>
        </Field>
        {!canManage&&<Alert type="info" showIcon
          message={t("当前角色只能查看；修改需要 write:policy 权限。")}/>}
      </div>
    </Card>

    <Card size="small" title={t("级别定义")} style={{marginTop:12}}>
      <Typography.Paragraph type="secondary">
        {t("固定四级有序枚举。级别必须能比较、能排序，因此不允许租户增删；租户可配的是默认级别与目的地矩阵。")}
      </Typography.Paragraph>
      <Table<SensitivityLevelInfo> rowKey="code" size="small" columns={levelColumns}
        dataSource={settings?.levels ?? []} loading={loading} pagination={false}/>
    </Card>

    <Card size="small" title={t("外发目的地矩阵")} style={{marginTop:12}}>
      <Typography.Paragraph type="secondary">
        {t("来自进程级配置 DATA_EGRESS_ALLOWLIST，按「目的地 × 级别」判定；这里只读。字符串条目等价于不限级别（兼容旧配置）。")}
      </Typography.Paragraph>
      <Table<EgressDestination> rowKey="target" size="small" columns={egressColumns}
        dataSource={settings?.egress ?? []} pagination={false}
        locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={t("没有配置外发目的地：开启 DATA_EGRESS_ENABLED 后，所有外发都会被拒绝。")}/>}}/>
    </Card>
  </div>;
}
