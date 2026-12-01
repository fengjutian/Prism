import {useState} from "react";
import type {FormEvent} from "react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent,Skill} from "../../types";

const MAX_BINDINGS=20;

export function SkillBindings({agent,skills,canBind,onUpdated,onError}:{
  agent:Agent;skills:Skill[];canBind:boolean;
  onUpdated:(agent:Agent)=>void;onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const [selected,setSelected]=useState(agent.skill_names);
  const [saved,setSaved]=useState(false);
  const [busy,setBusy]=useState(false);
  const available=new Map(skills.map(skill=>[skill.name,skill]));
  const names=[...new Set([...skills.map(skill=>skill.name),...selected])];
  const dirty=agent.skill_names.length!==selected.length
    || agent.skill_names.some(name=>!selected.includes(name));

  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if(!canBind || !dirty || busy || selected.length>MAX_BINDINGS) return;
    setBusy(true);
    try {
      const updated=await api.setAgentSkills(agent.id,selected);
      setSelected(updated.skill_names);
      onUpdated(updated);
      setSaved(true);
    } catch(error) { onError(error); }
    finally { setBusy(false); }
  }

  return <form className="stack skill-bindings" onSubmit={save} aria-busy={busy}>
    <fieldset disabled={!canBind || busy}>
      <legend>{t("选择要绑定的技能")}</legend>
      {names.length===0 && <p className="muted">{t("还没有技能。")}</p>}
      {names.map(name=>{
        const checked=selected.includes(name);
        const skill=available.get(name);
        return <label key={name} className="skill-option">
          <input type="checkbox" checked={checked}
            disabled={!checked && (!skill || selected.length>=MAX_BINDINGS)}
            onChange={event=>{
              const bind=event.target.checked;
              setSaved(false);
              setSelected(current=>bind ? [...current,name] : current.filter(item=>item!==name));
            }}/>
          <span>{name}</span>
          {!skill && <small className="muted">{t("技能不可用")}</small>}
          {skill && !skill.enabled && <small className="muted">{t("已停用")}</small>}
        </label>;
      })}
    </fieldset>
    <small className="muted">{t("已选择 {0}/{1} 个技能",selected.length,MAX_BINDINGS)}</small>
    {canBind ? <button className="primary" type="submit" disabled={!dirty || busy || selected.length>MAX_BINDINGS}>
      {t("保存技能绑定")}
    </button> : <small className="muted">{t("当前角色只能查看技能绑定。")}</small>}
    {saved && <p className="ok" role="status">{t("技能绑定已保存。")}</p>}
  </form>;
}
