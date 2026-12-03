import {useCallback,useEffect,useRef,useState} from "react";
import {useNavigate} from "react-router-dom";
import {
  Alert, Button, Descriptions, Empty, Input, List, Select, Space, Table, Tabs, Tag, Typography,
} from "../../shared/ui/kit";
import {Building2, Users, Boxes, HardDrive} from "lucide-react";
import type {TableColumnsType} from "../../shared/ui/kit";
import {ApiError,api} from "../../api";
import type {Me,Membership,Tenant} from "../../types";
import {time} from "../../shared/format";
import {BackupPanel} from "../backup/BackupPanel";
import {usePreferences} from "../../preferences/Preferences";
import {Button as UiButton} from "../../shared/ui/controls";
import {ModelProviders} from "./ModelProviders";
import {useServerStatus} from "../../desktop/useServerStatus";

const ROLES=["viewer","developer","admin"] as const;
type Role=(typeof ROLES)[number];

function ModelDiscoveryPanel({onError}:{onError:(err:unknown)=>void}) {
  const {t}=usePreferences();
  const [models,setModels]=useState<string[]|null>(null);
  const [checking,setChecking]=useState(false);

  async function check() {
    setChecking(true);
    setModels(null);
    try { setModels((await api.discoverModels()).models); }
    catch(err) { onError(err); }
    finally { setChecking(false); }
  }

  return <div className="ui-dialog-form" aria-busy={checking}>
    <section aria-label={t("默认供应商")}>
      <strong>{t("默认供应商")}</strong>
      <ul className="model-provider-presets">
        {["MiniMax","DeepSeek"].map((provider)=><li key={provider}>{provider}</li>)}
      </ul>
      <p className="muted">{t("连接测试使用服务端当前配置，实际可用模型以测试结果为准。")}</p>
    </section>
    <UiButton style={{justifySelf:"start"}} onClick={()=>void check()} disabled={checking}>
      {checking?t("检查中…"):t("测试连接并列出模型")}
    </UiButton>
    {models&&<Alert type="success" showIcon message={`${t("目录连接成功 ·")} ${models.length} ${t("个模型")}`}
      description={models.length>0&&<details>
        <summary>{t("查看模型 ID")}</summary>
        <List size="small" dataSource={models}
          renderItem={(model)=><List.Item><Typography.Text code>{model}</Typography.Text></List.Item>}/>
      </details>}/>}
  </div>;
}

export function OrganizationPanel({me,onError,onRestored}:{
  me:Me|null;onError:(err:unknown)=>void;onRestored:()=>void;
}) {
  const {t,language}=usePreferences();
  const navigate=useNavigate();
  const [tenant,setTenant]=useState<Tenant|null>(null);
  const [members,setMembers]=useState<Membership[]>([]);
  const [subject,setSubject]=useState("");
  const [role,setRole]=useState<Role>("viewer");
  const [newTenantId,setNewTenantId]=useState("");
  const [newTenantName,setNewTenantName]=useState("");
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);
  /** 首屏取数失败：就地显示并提供重试，而不是只往全局提示条扔一句就没了。 */
  const [loadError,setLoadError]=useState<{message:string;network:boolean}|null>(null);
  const [activeTab,setActiveTab]=useState("members");

  const canManage=me?.permissions.includes("write:members") ?? false;

  const reload=useCallback(async()=>{
    setLoading(true);
    try {
      const [current,page]=await Promise.all([api.currentTenant(),api.memberships()]);
      setTenant(current);
      setMembers(page.items);
      setLoadError(null);
    } catch(err) {
      setLoadError({
        message:err instanceof Error?err.message:String(err),
        network:err instanceof ApiError&&err.status===0,
      });
    } finally { setLoading(false); }
  },[]);

  useEffect(()=>{ void reload(); },[reload]);

  // 后端可能比窗口晚起来：探测从离线回到在线时补一次取数。
  // 没有这一步，一次「服务端还没响应」就会把页面永久留在空表上，只能切页刷新。
  const serverStatus=useServerStatus().status;
  const previousStatus=useRef(serverStatus);
  useEffect(()=>{
    const was=previousStatus.current;
    previousStatus.current=serverStatus;
    if(serverStatus==="online"&&was==="offline") void reload();
  },[serverStatus,reload]);

  async function addMember() {
    if(!subject.trim()) return;
    setBusy(true);
    try {
      await api.addMembership({subject:subject.trim(),role});
      setSubject("");
      await reload();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function changeRole(membership:Membership,next:Role) {
    setBusy(true);
    try {
      await api.updateMembership(membership.id,next);
      await reload();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function remove(membership:Membership) {
    setBusy(true);
    try {
      await api.removeMembership(membership.id);
      await reload();
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  async function createTenant() {
    if(!newTenantId.trim()) return;
    setBusy(true);
    try {
      await api.createTenant({id:newTenantId.trim(),name:newTenantName.trim()||newTenantId.trim()});
      setNewTenantId(""); setNewTenantName("");
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  const columns:TableColumnsType<Membership>=[
    {title:t("成员"),dataIndex:"subject",key:"subject",
      render:(value:string)=><Typography.Text code>{value}</Typography.Text>},
    {title:t("角色"),dataIndex:"role",key:"role",width:150,
      render:(value:Role,item)=>canManage
        ? <Select size="small" value={value} disabled={busy} style={{width:120}}
          onChange={(next)=>void changeRole(item,next as Role)}
          options={ROLES.map((option)=>({value:option,label:option}))}/>
        : <Tag>{value}</Tag>},
    {title:t("加入时间"),dataIndex:"created_at",key:"created_at",width:170,
      render:(value:string)=><Typography.Text type="secondary">{time(value,language)}</Typography.Text>},
    {title:"",key:"actions",width:90,align:"right",
      render:(_,item)=><Button type="text" danger size="small" disabled={!canManage||busy}
        onClick={()=>void remove(item)}>{t("移除")}</Button>},
  ];

  return <div className="workspace-page">
    {loadError&&<Alert type="error" showIcon
      message={t("组织数据加载失败")}
      description={<>
        <div>{loadError.message}</div>
        <small className="muted">{t("连接恢复后会自动重试，也可以立即重试。")}</small>
      </>}
      action={<Space size="small">
        <Button size="small" loading={loading} onClick={()=>void reload()}>{t("重试")}</Button>
        {loadError.network&&<Button size="small" type="text"
          onClick={()=>navigate("/settings")}>{t("服务器设置")}</Button>}
      </Space>}/>
    }
    <Tabs className="workspace-tabs" activeKey={activeTab} onChange={setActiveTab}
      tabBarExtraContent={activeTab==="tenant"
        ? <Tag>{me?.role ?? "?"}</Tag>
        : activeTab==="members"
          ? <span className="workspace-tabs-hint">
            {t("OIDC 用户的角色以此处为准，会覆盖 token 里的 claim")}
          </span>
          : undefined}
      items={[
      {key:"tenant",icon:<Building2 className="workspace-tab-icon" aria-hidden="true"/>,label:t("当前租户"),
        children:<div className="workspace-tabs-pane">
        {tenant
          ? <Descriptions size="small" column={1} items={[
            {key:"name",label:t("名称"),children:tenant.name},
            {key:"id",label:t("租户 ID"),children:<Typography.Text code>{tenant.id}</Typography.Text>},
            {key:"status",label:t("状态"),children:<Tag color={tenant.status==="active"?"success":"error"}>
              {tenant.status}</Tag>},
          ]}/>
          : <Typography.Text type="secondary">
            {loadError?t("数据未加载"):t("加载中…")}
          </Typography.Text>}

        <Typography.Title level={5} style={{marginTop:18}}>{t("开通新租户")}</Typography.Title>
        {canManage
          ? <div className="stack">
            <Input value={newTenantId} onChange={(event)=>setNewTenantId(event.target.value)}
              placeholder={t("租户 ID，例如 acme")}/>
            <Input value={newTenantName} onChange={(event)=>setNewTenantName(event.target.value)}
              placeholder={t("显示名称（可选）")}/>
            <small className="muted">
              {t("开通后还需要为该租户签发 API Key（POST /api-keys 带 tenant_id）才能使用。")}
            </small>
            <Button type="primary" disabled={busy||!newTenantId.trim()}
              onClick={()=>void createTenant()}>{t("开通租户")}</Button>
          </div>
          : <Typography.Text type="secondary">{t("当前角色无权开通租户（需要 admin）。")}</Typography.Text>}
      </div>},

      {key:"members",icon:<Users className="workspace-tab-icon" aria-hidden="true"/>,label:t("成员"),
        children:<div className="workspace-tabs-pane">
        {canManage
          ? <Space.Compact style={{width:"100%",marginBottom:14}}>
            <Input value={subject} onChange={(event)=>setSubject(event.target.value)}
              placeholder={t("成员标识，例如 oidc:user-1")}/>
            <Select value={role} onChange={(next)=>setRole(next as Role)} style={{width:120}}
              options={ROLES.map((option)=>({value:option,label:option}))}/>
            <Button type="primary" disabled={busy||!subject.trim()}
              onClick={()=>void addMember()}>{t("加入")}</Button>
          </Space.Compact>
          : <Typography.Text type="secondary">{t("当前角色无权管理成员（需要 admin）。")}</Typography.Text>}

        <Table<Membership> rowKey="id" size="small" columns={columns} dataSource={members}
          loading={loading} pagination={false} scroll={{x:520}}
          locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={loadError?t("数据未加载"):t("该租户还没有成员。")}/>}}/>
      </div>},
      ...(me?.permissions.includes("write:keys") ? [{
        key:"models",icon:<Boxes className="workspace-tab-icon" aria-hidden="true"/>,label:t("模型目录"),
        children:<div className="workspace-tabs-pane">
            {me.platform_admin&&me.role==="admin"
              ? <ModelProviders onError={onError}/>
              : <>
                <p className="muted">{t("新增和编辑模型供应商需要平台超管权限。")}</p>
                <ModelDiscoveryPanel onError={onError}/>
              </>}
          </div>,
      }] : []),
      ...(tenant&&me?.permissions.includes("write:agents") ? [{
        key:"backup",icon:<HardDrive className="workspace-tab-icon" aria-hidden="true"/>,label:t("备份与恢复"),
        children:<div className="workspace-tabs-pane">
          <BackupPanel key={tenant.id} tenantId={tenant.id} onError={onError} onRestored={onRestored}/>
        </div>,
      }] : []),
    ]}/>
  </div>;
}
