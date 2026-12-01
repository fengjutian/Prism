import {usePreferences} from "../../preferences/Preferences";
import {useCallback,useEffect,useState} from "react";
import {api} from "../../api";
import type {Approval} from "../../types";
import {time} from "../../shared/format";

export function ApprovalPanel({onError,onChanged}:{onError:(err:unknown)=>void;onChanged?:()=>void}) {
  const {t,language}=usePreferences();
  const [items,setItems]=useState<Approval[]>([]);
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);

  const reload = useCallback(async () => {
    try { setItems((await api.approvals()).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ reload(); },[reload]);

  async function decide(item:Approval, action:"approve"|"reject"){
    setBusy(true);
    try{
      if(action==="approve") await api.approve(item.id);
      else await api.reject(item.id,t("前端拒绝"));
      await reload();
      onChanged?.();
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>{t("人工审批")}</h3>
      <p className="muted">
        {t("标记了「需要审批」的工具，在真正执行前会停下来等人确认。 批准后工具执行，并从检查点续跑同一次运行；拒绝则把结果告诉模型，让它自行收尾。")}
      </p>
      <button className="ghost" onClick={()=>reload()} disabled={busy}>{t("刷新")}</button>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{t("待审批")}</b><small>{items.length} {t("条等待处理")}</small></div>
      </div>
      <div className="panel-body">
        {items.map(item=><div className="approval-card" key={item.id}>
          <div className="approval-head">
            <b>{item.tool_name}</b>
            <small className="muted">{time(item.created_at,language)}</small>
          </div>
          <pre className="approval-args">{JSON.stringify(item.arguments,null,2)}</pre>
          <div className="actions">
            <button className="primary" disabled={busy} onClick={()=>decide(item,"approve")}>{t("批准并执行")}</button>
            <button className="ghost" disabled={busy} onClick={()=>decide(item,"reject")}>{t("拒绝")}</button>
          </div>
        </div>)}
        {!items.length && <p className="muted">{loading ? t("加载中…") : t("没有待审批的调用。")}</p>}
      </div>
    </section>
  </div>;
}
