import {usePreferences} from "../../preferences/Preferences";
import {useCallback,useEffect,useState} from "react";
import {api,downloadArtifact} from "../../api";
import type {Artifact} from "../../types";
import {time} from "../../shared/format";

function fileSize(bytes:number):string {
  if(bytes<1024) return `${bytes} B`;
  if(bytes<1024*1024) return `${(bytes/1024).toFixed(1)} KB`;
  return `${(bytes/1024/1024).toFixed(1)} MB`;
}

export function ArtifactPanel({onError,initialFocus}:{
  onError:(err:unknown)=>void;initialFocus:Artifact|null;
}) {
  const {t,language}=usePreferences();
  const [items,setItems]=useState<Artifact[]>([]);
  const [total,setTotal]=useState(0);
  const [toolName,setToolName]=useState("");
  const [runId,setRunId]=useState("");
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);
  const [copied,setCopied]=useState("");
  const [focused,setFocused]=useState(initialFocus);
  const shown=focused ? [focused,...items.filter(item=>item.id!==focused.id)] : items;

  const reload=useCallback(async()=>{
    setBusy(true);
    try{
      const page=await api.artifacts({
        tool_name:toolName.trim()||undefined,
        run_id:runId.trim()||undefined,
        limit:100,
      });
      setItems(page.items);
      setTotal(page.total);
    }catch(err){onError(err);}
    finally{setLoading(false);setBusy(false);}
  },[toolName,runId,onError]);

  useEffect(()=>{reload();},[reload]);

  async function download(item:Artifact){
    try{await downloadArtifact(item.id,item.path.split("/").pop() ?? item.path);}
    catch(err){onError(err);}
  }

  /** 复制产物 id：它就是输入挂载参数（file_id）要填的值。 */
  async function copyId(item:Artifact){
    try{
      if(!navigator.clipboard) throw new Error(t("当前环境不支持剪贴板"));
      await navigator.clipboard.writeText(item.id);
      setCopied(item.id);
      setTimeout(()=>setCopied(current=>current===item.id?"":current),1500);
    }catch(err){onError(err);}
  }

  return <div className="layout panel-layout">
    <section className="sessions">
      <h3>{t("筛选")}</h3>
      <div className="stack">
        <label className="muted" htmlFor="artifact-tool">{t("工具名")}</label>
        <input id="artifact-tool" className="field" value={toolName}
          placeholder={t("留空表示全部")} onChange={e=>{setFocused(null);setToolName(e.target.value);}}/>
        <label className="muted" htmlFor="artifact-run">{t("运行 ID")}</label>
        <input id="artifact-run" className="field" value={runId}
          placeholder={t("留空表示全部")} onChange={e=>{setFocused(null);setRunId(e.target.value);}}/>
      </div>
      <p className="muted">
        {t("产物来自隔离执行器。想把它喂给下一次执行，就复制这里的 id， 填进工具声明的输入参数（")}<code>config.inputs</code> {t("里的")} <code>argument</code>）。
      </p>
      <button className="ghost" onClick={reload} disabled={busy}>{t("刷新")}</button>
    </section>

    <section className="chat">
      <div className="chat-head">
        <div><b>{t("产物")}</b><small>{t("共")} {total} {t("个")}</small></div>
        <span>● {loading ? "…" : "ok"}</span>
      </div>
      <div className="panel-body">
        <table className="table">
          <thead><tr>
            <th>{t("路径")}</th><th>{t("工具")}</th><th>{t("大小")}</th><th>{t("生成时间")}</th><th>{t("产物 ID")}</th><th>{t("操作")}</th>
          </tr></thead>
          <tbody>
            {shown.map(item=><tr key={item.id} className={focused?.id===item.id?"search-match":undefined}>
              <td>{focused?.id===item.id && <small className="muted">{t("搜索命中")} · </small>}{item.path}</td>
              <td className="muted">{item.tool_name}</td>
              <td className="muted">{fileSize(item.size_bytes)}</td>
              <td className="muted small">{time(item.created_at,language)}</td>
              <td><code className="artifact-id" title={item.id}>{item.id.slice(0,8)}</code></td>
              <td>
                <div className="actions">
                  <button className="ghost" onClick={()=>download(item)}>{t("下载")}</button>
                  <button className="ghost" onClick={()=>copyId(item)}>
                    {copied===item.id ? t("已复制") : t("复制 ID")}
                  </button>
                </div>
              </td>
            </tr>)}
          </tbody>
        </table>
        {!shown.length && <p className="muted">{loading ? t("加载中…") : t("还没有产物。")}</p>}
      </div>
    </section>
  </div>;
}
