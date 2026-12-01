import {useEffect,useRef,useState} from "react";
import type {FormEvent} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent,Page,Skill} from "../../types";
import {SkillBindings} from "./SkillBindings";
import "./skills.css";

const MAX_FILE_BYTES=104003;
const PAGE_SIZE=100;

async function loadAll<T>(fetch:(offset:number,limit:number)=>Promise<Page<T>>):Promise<T[]> {
  const items:T[]=[];
  while(true) {
    const page=await fetch(items.length,PAGE_SIZE);
    items.push(...page.items);
    if(!page.items.length || items.length>=page.total) return items;
  }
}

export function SkillsPanel({canManage,canBind,onAgentUpdated,onError}:{
  canManage:boolean;canBind:boolean;onAgentUpdated:(agent:Agent)=>void;onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const input=useRef<HTMLInputElement>(null);
  const [file,setFile]=useState<File|null>(null);
  const [busy,setBusy]=useState(false);
  const [imported,setImported]=useState<Skill|null>(null);
  const [skills,setSkills]=useState<Skill[]>([]);
  const [agents,setAgents]=useState<Agent[]>([]);
  const [agentId,setAgentId]=useState("");
  const [loading,setLoading]=useState(true);
  const selectedAgent=agents.find(agent=>agent.id===agentId);

  useEffect(()=>{
    let stale=false;
    Promise.all([loadAll(api.skills),loadAll(api.agents)]).then(([loadedSkills,loadedAgents])=>{
      if(stale) return;
      setSkills(loadedSkills);
      setAgents(loadedAgents);
    }).catch(error=>{if(!stale) onError(error);})
      .finally(()=>{if(!stale) setLoading(false);});
    return ()=>{stale=true;};
  },[onError]);

  function updateAgent(updated:Agent) {
    setAgents(current=>current.map(agent=>agent.id===updated.id ? updated : agent));
    onAgentUpdated(updated);
  }

  async function toggle(skill:Skill) {
    if(!canManage || busy) return;
    setBusy(true);
    try {
      const updated=await api.setSkillEnabled(skill.id,!skill.enabled);
      setSkills(current=>current.map(item=>item.id===updated.id ? updated : item));
    } catch(error) { onError(error); }
    finally { setBusy(false); }
  }

  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if(!canManage || !file || busy || loading) return;
    if(file.size>MAX_FILE_BYTES) {
      onError(new Error(t("技能文件过大。")));
      return;
    }
    setBusy(true);
    setImported(null);
    try {
      const bytes=await file.arrayBuffer();
      let markdown:string;
      try { markdown=new TextDecoder("utf-8",{fatal:true}).decode(bytes); }
      catch { throw new Error(t("请使用 UTF-8 编码保存技能文件。")); }
      const skill=await api.importSkill(markdown);
      setImported(skill);
      setSkills(current=>[...current,skill].sort((a,b)=>a.name.localeCompare(b.name)));
      setFile(null);
      if(input.current) input.current.value="";
    } catch(error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  return <div className="skills-layout">
    <section className="chat">
      <div className="chat-head"><b>{t("导入本地技能")}</b></div>
      <div className="panel-body">
        <p className="muted">{t("上传 SKILL.md。YAML 文件头提供名称和描述，Markdown 正文成为技能指令。")}</p>
        {canManage ? <form className="stack skill-import-form" onSubmit={submit} aria-busy={busy}>
          <label htmlFor="skill-file">{t("选择 Markdown 技能文件")}</label>
          <input id="skill-file" className="field" ref={input} type="file" accept=".md,text/markdown"
            disabled={busy} onChange={event=>{
              setFile(event.target.files?.[0] ?? null);
              setImported(null);
            }}/>
          <button className="primary" type="submit" disabled={!file || busy || loading}>
            {t(busy?"正在导入…":"导入技能")}
          </button>
        </form> : <p className="muted">{t("导入技能需要管理员权限。")}</p>}
        {imported && <div className="skill-import-result" role="status">
          <p>{t("已导入技能「{0}」。",imported.name)}</p>
          {imported.description && <p>{imported.description}</p>}
          <p className="muted">{t("在下方为 Agent 绑定技能。")}</p>
        </div>}
      </div>
    </section>
    <section className="chat">
      <div className="chat-head"><b>{t("技能列表")}</b></div>
      <div className="panel-body">
        {loading ? <p className="muted">{t("加载中…")}</p>
          : !skills.length ? <p className="muted">{t("还没有技能。")}</p>
          : <ul className="skill-list">
            {skills.map(skill=><li className="row" key={skill.id}>
              <div>
                <b>{skill.name}</b>
                {skill.description && <p className="muted">{skill.description}</p>}
                <small className={skill.enabled?"ok":"muted"}>{t(skill.enabled?"已启用":"已停用")}</small>
              </div>
              {canManage && <button className="ghost" type="button" disabled={busy}
                aria-label={t(skill.enabled?"停用技能 {0}":"启用技能 {0}",skill.name)}
                onClick={()=>void toggle(skill)}>{t(skill.enabled?"停用":"启用")}</button>}
            </li>)}
          </ul>}
      </div>
    </section>
    <section className="chat">
      <div className="chat-head"><b>{t("Agent 技能绑定")}</b></div>
      <div className="panel-body">
        <p className="muted">{t("停用技能后，已有绑定会保留，Agent 运行时会跳过该技能。")}</p>
        <label htmlFor="skill-agent">{t("选择 Agent")}</label>
        <select id="skill-agent" className="field" value={agentId} onChange={event=>setAgentId(event.target.value)}>
          <option value="">{t("选择 Agent")}</option>
          {agents.map(agent=><option key={agent.id} value={agent.id}>{agent.name}</option>)}
        </select>
        {selectedAgent && <SkillBindings key={selectedAgent.id} agent={selectedAgent} skills={skills}
          canBind={canBind} onUpdated={updateAgent} onError={onError}/>}
      </div>
    </section>
  </div>;
}
