import {useState} from "react";
import {Button} from "../../shared/ui/controls";
import {memoryTransferApi} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent} from "../../types";

export function MemoryTransfer({agents,onError,onImported}:{
  agents:Agent[];onError:(error:unknown)=>void;onImported:()=>void;
}) {
  const {t}=usePreferences();
  const [agentId,setAgentId]=useState("");
  const [file,setFile]=useState<File|null>(null);
  const [operation,setOperation]=useState<"export"|"import"|null>(null);
  const [summary,setSummary]=useState<{created:number;skipped:number}|null>(null);
  const agent=agents.find(item=>item.id===agentId);
  const busy=operation!==null;

  async function download() {
    if(!agent||busy) return;
    setOperation("export");
    try { await memoryTransferApi.download(agent.id); }
    catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  async function upload() {
    if(!agent||!file||busy) return;
    setSummary(null);
    setOperation("import");
    try {
      setSummary(await memoryTransferApi.upload(agent.id,file));
      setFile(null);
      onImported();
    } catch(error) { onError(error); }
    finally { setOperation(null); }
  }

  return <section className="ui-dialog-form memory-transfer" aria-busy={busy}>
    <p className="muted">{t("只迁移所选 Agent 的专属记忆。导入为追加，重复条目跳过。")}</p>
    <label>{t("选择 Agent")}
      <select className="ui-input" value={agent?.id ?? ""} disabled={busy} onChange={(event)=>{
        setAgentId(event.target.value);
        setFile(null);
        setSummary(null);
      }}>
        <option value="">{t("选择 Agent")}</option>
        {agents.map((item)=><option key={item.id} value={item.id}>{item.name}</option>)}
      </select>
    </label>
    <Button disabled={!agent||busy} onClick={()=>void download()}>
      {t(operation==="export"?"正在导出…":"导出记忆 JSON")}
    </Button>
    <label>{t("选择记忆 JSON 文件")}
      <input key={agentId} className="ui-input" type="file" accept=".json,application/json"
        disabled={!agent||busy} onChange={(event)=>{
          setFile(event.currentTarget.files?.[0] ?? null);
          setSummary(null);
          event.currentTarget.value="";
        }}/>
    </label>
    {file&&<small className="muted">{file.name}</small>}
    <Button variant="primary" disabled={!agent||!file||busy} onClick={()=>void upload()}>
      {t("导入到 {0}",agent?.name ?? "Agent")}
    </Button>
    {summary&&<p role="status">{t("已新增 {0} 条，跳过 {1} 条。",summary.created,summary.skipped)}</p>}
  </section>;
}
