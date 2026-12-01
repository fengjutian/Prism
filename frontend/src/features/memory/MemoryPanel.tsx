import {usePreferences} from "../../preferences/Preferences";
import {useCallback,useEffect,useState} from "react";
import {api} from "../../api";
import type {Agent,Me,Memory as MemoryRow} from "../../types";
import {time} from "../../shared/format";
import {MemoryTransfer} from "./MemoryTransfer";

export function MemoryPanel({agents,me,onError,initialFocus}:{
  agents:Agent[];me:Me|null;onError:(err:unknown)=>void;initialFocus:MemoryRow|null;
}) {
  const {t,language}=usePreferences();
  const [items,setItems]=useState<MemoryRow[]>([]);
  const [content,setContent]=useState("");
  const [scope,setScope]=useState("");
  const [query,setQuery]=useState("");
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);
  const [focused,setFocused]=useState(initialFocus);
  const shown=focused ? [focused,...items.filter(item=>item.id!==focused.id)] : items;

  const reload = useCallback(async (q?:string) => {
    try { setItems((await api.memories(q)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ reload(); },[reload]);

  async function add(event:React.FormEvent){
    event.preventDefault();
    if(!content.trim()) return;
    setBusy(true);
    try{
      await api.createMemory({content:content.trim(), agent_id:scope||undefined});
      setContent("");
      await reload(query||undefined);
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function remove(item:MemoryRow){
    setBusy(true);
    try{
      await api.deleteMemory(item.id);
      if(focused?.id===item.id) setFocused(null);
      await reload(query||undefined);
    }
    catch(err){onError(err);}
    finally{setBusy(false);}
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>{t("记一条")}</h3>
      <form className="stack" onSubmit={add}>
        <textarea className="field" rows={4} value={content} onChange={e=>setContent(e.target.value)}
          placeholder={t("值得跨会话记住的事实，例如：项目统一使用深色主题")} />
        <select className="field" value={scope} onChange={e=>setScope(e.target.value)}>
          <option value="">{t("租户级（所有 Agent 可见）")}</option>
          {agents.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <button className="primary" type="submit" disabled={busy || !content.trim()}>{t("保存记忆")}</button>
      </form>
      <h3>{t("检索")}</h3>
      <div className="inline-form">
        <input className="field" value={query} onChange={e=>setQuery(e.target.value)} placeholder={t("按关键词过滤")} />
        <button className="ghost" type="button" onClick={()=>{
          setFocused(null);
          void reload(query||undefined);
        }} disabled={busy}>{t("搜索")}</button>
      </div>
      <p className="muted">
        {t("运行时按词法相关度自动注入相关条目（最多 5 条）。这是关键词召回，不是语义检索。")}
      </p>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{t("长期记忆")}</b><small>{shown.length} {t("条")}</small></div>
      </div>
      <div className="panel-body">
        <table className="table">
          <thead><tr><th>{t("内容")}</th><th>{t("范围")}</th><th>{t("时间")}</th><th></th></tr></thead>
          <tbody>
            {shown.map(item=><tr key={item.id} className={focused?.id===item.id?"search-match":undefined}>
              <td>{focused?.id===item.id && <small className="muted">{t("搜索命中")} · </small>}{item.content}</td>
              <td className="muted small">{item.agent_id ? "Agent" : t("租户")}</td>
              <td className="muted small">{time(item.created_at,language)}</td>
              <td className="actions">
                <button className="ghost" disabled={busy} onClick={()=>remove(item)}>{t("删除")}</button>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!shown.length && <p className="muted">{loading ? t("加载中…") : t("还没有记忆。")}</p>}
        {me?.permissions.includes("write:agents") &&
          <MemoryTransfer agents={agents} onError={onError} onImported={()=>reload(query||undefined)}/>}
      </div>
    </section>
  </div>;
}
