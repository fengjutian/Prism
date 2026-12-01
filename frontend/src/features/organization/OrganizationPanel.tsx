import {usePreferences} from "../../preferences/Preferences";
import {BackupPanel} from "../backup/BackupPanel";
import {useCallback,useEffect,useState} from "react";
import {api} from "../../api";
import type {Me,Membership,Tenant} from "../../types";
import {time} from "../../shared/format";

const ROLES = ["viewer", "developer", "admin"] as const;
type Role = (typeof ROLES)[number];

function ModelDiscoveryPanel({onError}:{onError:(err:unknown)=>void}) {
  const {t}=usePreferences();
  const [models,setModels]=useState<string[]|null>(null);
  const [checking,setChecking]=useState(false);

  async function check(){
    setChecking(true);
    setModels(null);
    try{setModels((await api.discoverModels()).models);}
    catch(err){onError(err);}
    finally{setChecking(false);}
  }

  return <div className="stack">
    <h3>{t("模型目录")}</h3>
    <button className="ghost" onClick={check} disabled={checking}>
      {checking?t("检查中…"):t("测试连接并列出模型")}
    </button>
    {models && <p role="status">{t("目录连接成功 ·")} {models.length} {t("个模型")}</p>}
    {models && models.length>0 && <details>
      <summary>{t("查看模型 ID")}</summary>
      <ul>{models.map(model=><li key={model}><code>{model}</code></li>)}</ul>
    </details>}
  </div>;
}

export function OrganizationPanel({me,onError,onRestored}:{
  me:Me|null;onError:(err:unknown)=>void;onRestored:()=>void;
}) {
  const {t,language}=usePreferences();
  const [tenant,setTenant]=useState<Tenant|null>(null);
  const [members,setMembers]=useState<Membership[]>([]);
  const [subject,setSubject]=useState("");
  const [role,setRole]=useState<Role>("viewer");
  const [newTenantId,setNewTenantId]=useState("");
  const [newTenantName,setNewTenantName]=useState("");
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);

  const canManage = me?.permissions.includes("write:members") ?? false;

  const reload = useCallback(async () => {
    try {
      const [current,page] = await Promise.all([api.currentTenant(),api.memberships()]);
      setTenant(current);
      setMembers(page.items);
    } catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(() => { reload(); },[reload]);

  async function addMember(event:React.FormEvent) {
    event.preventDefault();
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

  async function createTenant(event:React.FormEvent) {
    event.preventDefault();
    if(!newTenantId.trim()) return;
    setBusy(true);
    try {
      await api.createTenant({
        id:newTenantId.trim(),
        name:newTenantName.trim() || newTenantId.trim(),
      });
      setNewTenantId("");
      setNewTenantName("");
    } catch(err) { onError(err); }
    finally { setBusy(false); }
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>{t("当前租户")}</h3>
      {tenant
        ? <div className="row">
            <div>
              <b>{tenant.name}</b>
              <small className="muted"><code>{tenant.id}</code> · {tenant.status}</small>
            </div>
            <span className={tenant.status==="active"?"ok":"no"}>●</span>
          </div>
        : <p className="muted">{t("加载中…")}</p>}

      <h3>{t("开通新租户")}</h3>
      {canManage
        ? <form className="stack" onSubmit={createTenant}>
            <input className="field" value={newTenantId} onChange={e => setNewTenantId(e.target.value)}
              placeholder={t("租户 ID，例如 acme")} />
            <input className="field" value={newTenantName} onChange={e => setNewTenantName(e.target.value)}
              placeholder={t("显示名称（可选）")} />
            <small className="muted">
              {t("开通后还需要为该租户签发 API Key（POST /api-keys 带 tenant_id）才能使用。")}
            </small>
            <button className="primary" type="submit" disabled={busy || !newTenantId.trim()}>{t("开通租户")}</button>
          </form>
        : <p className="muted">{t("当前角色无权开通租户（需要 admin）。")}</p>}
        {me?.permissions.includes("write:keys") && <ModelDiscoveryPanel onError={onError}/>}
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{t("成员")}</b><small>{t("OIDC 用户的角色以此处为准，会覆盖 token 里的 claim")}</small></div>
        <span>● {me?.role ?? "?"}</span>
      </div>
      <div className="panel-body">
        {canManage
          ? <form className="stack" onSubmit={addMember}>
              <div className="inline-form">
                <input className="field" value={subject} onChange={e => setSubject(e.target.value)}
                  placeholder={t("成员标识，例如 oidc:user-1")} />
                <select className="field compact" value={role} onChange={e => setRole(e.target.value as Role)}>
                  {ROLES.map(item => <option key={item} value={item}>{item}</option>)}
                </select>
                <button className="primary" type="submit" disabled={busy || !subject.trim()}>{t("加入")}</button>
              </div>
            </form>
          : <p className="muted">{t("当前角色无权管理成员（需要 admin）。")}</p>}

        <table className="table">
          <thead>
            <tr><th>{t("成员")}</th><th>{t("角色")}</th><th>{t("加入时间")}</th><th></th></tr>
          </thead>
          <tbody>
            {members.map(item => <tr key={item.id}>
              <td><code>{item.subject}</code></td>
              <td>
                {canManage
                  ? <select className="field compact" value={item.role} disabled={busy}
                      onChange={e => changeRole(item,e.target.value as Role)}>
                      {ROLES.map(option => <option key={option} value={option}>{option}</option>)}
                    </select>
                  : item.role}
              </td>
              <td className="muted small">{time(item.created_at,language)}</td>
              <td className="actions">
                <button className="ghost" disabled={!canManage || busy} onClick={() => remove(item)}>{t("移除")}</button>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!members.length && <p className="muted">{loading ? t("加载中…") : t("该租户还没有成员。")}</p>}
        {tenant && me?.permissions.includes("write:agents") &&
          <BackupPanel key={tenant.id} tenantId={tenant.id} onError={onError} onRestored={onRestored}/>}
      </div>
    </section>
  </div>;
}
