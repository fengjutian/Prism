import {Input as ShadInput} from "../../shared/ui/shadcn";
import {useRef,useState} from "react";
import {Download, FileUp, Upload} from "lucide-react";
import {Button, Select} from "../../shared/ui/controls";
import {memoryTransferApi} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent} from "../../types";

export function MemoryTransfer({agents,onError,onImported}:{
  agents:Agent[];onError:(error:unknown)=>void;onImported:()=>void;
}) {
  const {t}=usePreferences();
  const filePicker=useRef<HTMLInputElement>(null);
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
    <div className="memory-field">
      <span>Agent</span>
      <Select label={t("选择 Agent")} placeholder={t("选择 Agent")} value={agent?.id ?? ""}
        disabled={busy||!agents.length} options={agents.map((item)=>({value:item.id,label:item.name}))}
        onChange={(value)=>{
        setAgentId(value);
        setFile(null);
        setSummary(null);
      }}/>
    </div>
    <div className="memory-file-picker">
      <ShadInput ref={filePicker} hidden type="file" accept=".json,application/json"
        disabled={!agent||busy} onChange={(event)=>{
          setFile(event.currentTarget.files?.[0] ?? null);
          setSummary(null);
          event.currentTarget.value="";
        }}/>
      <Button disabled={!agent||busy} onClick={()=>filePicker.current?.click()}>
        <FileUp size={16} aria-hidden="true"/>{t("选择记忆 JSON 文件")}
      </Button>
      {file&&<small className="muted">{file.name}</small>}
    </div>
    <div className="memory-actions">
      <Button disabled={!agent||busy} onClick={()=>void download()}>
        <Download size={16} aria-hidden="true"/>{t(operation==="export"?"正在导出…":"导出记忆 JSON")}
      </Button>
      <Button variant="primary" disabled={!agent||!file||busy} onClick={()=>void upload()}>
        <Upload size={16} aria-hidden="true"/>{t("导入到 {0}",agent?.name ?? "Agent")}
      </Button>
    </div>
    {summary&&<p role="status">{t("已新增 {0} 条，跳过 {1} 条。",summary.created,summary.skipped)}</p>}
  </section>;
}
