import {useEffect,useState} from "react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {Button,Card,Field,Input} from "../../shared/ui/kit";
import type {Agent,Memory} from "../../types";

type Policy={profile:string;instructions:string;suppressed_ids:string[];reviewed_ids:string[]};
type Review={policy:Policy;pending:Memory[];decided:Memory[]};

export function MemoryPolicy({agents}:{agents:Agent[]}){
  const {t}=usePreferences();
  const [agentId,setAgentId]=useState("");
  return <Card size="small" title={t("强记忆与审阅")}>
    <label>{t("选择 Agent")}{" "}
      <select value={agentId} onChange={event=>setAgentId(event.target.value)}>
        <option value="">{t("请选择")}</option>
        {agents.map(agent=><option key={agent.id} value={agent.id}>{agent.name}</option>)}
      </select>
    </label>
    {agentId&&<Editor key={agentId} agentId={agentId}/>}
  </Card>;
}

function Editor({agentId}:{agentId:string}){
  const {t}=usePreferences();
  const [review,setReview]=useState<Review>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const path=`/agents/${agentId}/memory-policy`;
  useEffect(()=>{
    let active=true;
    request<Review>(path).then(value=>{if(active)setReview(value);})
      .catch(error=>{if(active)setError(String(error));});
    return ()=>{active=false;};
  },[path]);
  async function save(policy:Policy){
    setBusy(true);
    setError("");
    try{
      await request(path,{method:"PUT",body:JSON.stringify(policy)});
      setReview(await request<Review>(path));
    }catch(error){setError(String(error));}
    finally{setBusy(false);}
  }
  function decide(id:string,pause:boolean){
    if(!review)return;
    const policy=review.policy;
    void save({...policy,
      suppressed_ids:[...policy.suppressed_ids.filter(value=>value!==id),...(pause?[id]:[])],
      reviewed_ids:[...policy.reviewed_ids.filter(value=>value!==id),...(pause?[]:[id])],
    });
  }
  return <>
    {error&&<p role="alert">{error}</p>}
    {review&&<>
      <Field label={t("用户资料")}><Input.TextArea value={review.policy.profile} maxLength={4000}
        disabled={busy} onChange={event=>setReview({...review,policy:{...review.policy,profile:event.target.value}})}/></Field>
      <Field label={t("手工记忆")}><Input.TextArea value={review.policy.instructions} maxLength={4000}
        disabled={busy} onChange={event=>setReview({...review,policy:{...review.policy,instructions:event.target.value}})}/></Field>
      <Button disabled={busy} onClick={()=>void save(review.policy)}>{t("保存资料")}</Button>
      <h4>{t("待审记忆")}</h4>
      {!review.pending.length&&<p>{t("暂无待审记忆")}</p>}
      {review.pending.map(memory=><div key={memory.id}>
        <p>{memory.content}</p>
        <Button disabled={busy} onClick={()=>decide(memory.id,false)}>{t("保留召回")}</Button>{" "}
        <Button disabled={busy} onClick={()=>decide(memory.id,true)}>{t("暂停召回")}</Button>
      </div>)}
      {review.decided.length>0&&<h4>{t("已审记忆")}</h4>}
      {review.decided.map(memory=>{
        const paused=review.policy.suppressed_ids.includes(memory.id);
        return <div key={memory.id}><p>{memory.content} · {paused?t("已暂停"):t("允许召回")}</p>
          <Button disabled={busy} onClick={()=>decide(memory.id,!paused)}>
            {paused?t("恢复召回"):t("暂停召回")}
          </Button>
        </div>;
      })}
    </>}
  </>;
}
