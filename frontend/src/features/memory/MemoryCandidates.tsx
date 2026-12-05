import {useCallback,useEffect,useState} from "react";
import {Check,X} from "lucide-react";
import {Button,Card,Select} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Agent,MemoryCandidate} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

/** 提炼候选：库把 L0 证据提炼成 L1 候选，等人裁决后才成为原子事实。 */
export function MemoryCandidates({agents,onError,onChanged}:{
  agents:Agent[];onError:(err:unknown)=>void;onChanged:()=>void;
}) {
  const {t}=usePreferences();
  const [agentId,setAgentId]=useState("");
  const [items,setItems]=useState<MemoryCandidate[]>([]);
  const [busy,setBusy]=useState<string>("");
  const [error,setError]=useState("");

  const reload=useCallback(async (id:string)=>{
    try{
      setItems(await api.memoryCandidates(id));
      setError("");
    }catch(err){
      setError(String(err));
    }
  },[]);

  useEffect(()=>{
    if(!agentId){ setItems([]); return; }
    void reload(agentId);
  },[agentId,reload]);

  async function decide(candidate:MemoryCandidate,action:"promote"|"reject"){
    if(busy) return;
    setBusy(candidate.id);
    try{
      if(action==="promote") await api.promoteMemoryCandidate(agentId,candidate.id);
      else await api.rejectMemoryCandidate(agentId,candidate.id);
      await reload(agentId);
      onChanged();
    }catch(err){
      onError(err);
    }finally{
      setBusy("");
    }
  }

  return <Card size="small" title={t("提炼候选")}>
    <div className="memory-field">
      <span>{t("选择 Agent")}</span>
      <Select label={t("选择 Agent")} placeholder={t("请选择")} value={agentId}
        disabled={!agents.length}
        options={agents.map(agent=>({value:agent.id,label:agent.name}))}
        onChange={value=>setAgentId(String(value))}/>
    </div>
    {error&&<p role="alert">{error}</p>}
    {agentId&&!items.length&&<p className="muted">{t("暂无待审候选。")}</p>}
    {items.map(item=><article key={item.id} className="memory-candidate">
      <div className="memory-candidate-head">
        <strong>{item.assertion}</strong>
        <span className="muted">{item.subject} · {item.confidence} · {item.importance}</span>
      </div>
      <p className="memory-candidate-quote">{t("来源原话")}：{item.quote}</p>
      <div className="memory-actions">
        <Button disabled={Boolean(busy)} onClick={()=>void decide(item,"promote")}>
          <Check size={16} aria-hidden="true"/>{t("晋升")}
        </Button>
        <Button danger disabled={Boolean(busy)} onClick={()=>void decide(item,"reject")}>
          <X size={16} aria-hidden="true"/>{t("丢弃")}
        </Button>
      </div>
    </article>)}
  </Card>;
}
