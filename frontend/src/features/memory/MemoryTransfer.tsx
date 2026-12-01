import {useRef,useState} from "react";
import {memoryTransferApi} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent} from "../../types";
import "./memory-transfer.css";

export function MemoryTransfer({agents,onError,onImported}:{
  agents:Agent[];onError:(error:unknown)=>void;onImported:()=>void;
}) {
  const {t}=usePreferences();
  const [agentId,setAgentId]=useState("");
  const [file,setFile]=useState<File|null>(null);
  const [operation,setOperation]=useState<"export"|"import"|null>(null);
  const [summary,setSummary]=useState<{created:number;skipped:number}|null>(null);
  const input=useRef<HTMLInputElement>(null);
  const agent=agents.find(item=>item.id===agentId);
  const busy=operation!==null;

  function resetFile() {
    setFile(null);
    if(input.current) input.current.value="";
  }

  async function download() {
    if(!agent || busy) return;
    setOperation("export");
    try { await memoryTransferApi.download(agent.id); }
    catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  async function upload() {
    if(!agent || !file || busy) return;
    setSummary(null);
    setOperation("import");
    try {
      setSummary(await memoryTransferApi.upload(agent.id,file));
      resetFile();
      onImported();
    } catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  return <section className="memory-transfer" aria-labelledby="memory-transfer-heading" aria-busy={busy}>
    <h3 id="memory-transfer-heading">{t("Agent 记忆迁移")}</h3>
    <p className="muted">{t("只迁移所选 Agent 的专属记忆。导入为追加，重复条目跳过。")}</p>
    <div className="stack">
      <label htmlFor="memory-transfer-agent">{t("选择 Agent")}</label>
      <select id="memory-transfer-agent" className="field" value={agent?.id ?? ""} disabled={busy}
        onChange={event=>{setAgentId(event.target.value);resetFile();setSummary(null);}}>
        <option value="">{t("选择 Agent")}</option>
        {agents.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
      </select>
      <button className="ghost" type="button" disabled={!agent || busy} onClick={download}>
        {t(operation==="export"?"正在导出…":"导出记忆 JSON")}
      </button>
      <label htmlFor="memory-transfer-file">{t("选择记忆 JSON 文件")}</label>
      <input id="memory-transfer-file" className="field" ref={input} type="file"
        accept=".json,application/json" disabled={!agent || busy}
        onChange={event=>{setFile(event.target.files?.[0] ?? null);setSummary(null);}}/>
      <button className="primary" type="button" disabled={!agent || !file || busy} onClick={upload}>
        {operation==="import" ? t("正在导入…") : t("导入到 {0}",agent?.name ?? "Agent")}
      </button>
    </div>
    {summary && <p className="ok" role="status">{t("已新增 {0} 条，跳过 {1} 条。",summary.created,summary.skipped)}</p>}
  </section>;
}
