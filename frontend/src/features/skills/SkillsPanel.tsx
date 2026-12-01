import {useRef,useState} from "react";
import type {FormEvent} from "react";
import {api,type ImportedSkill} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import "./skills.css";

const MAX_FILE_BYTES=104003;

export function SkillsPanel({canImport,onError}:{
  canImport:boolean;onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const input=useRef<HTMLInputElement>(null);
  const [file,setFile]=useState<File|null>(null);
  const [busy,setBusy]=useState(false);
  const [imported,setImported]=useState<ImportedSkill|null>(null);

  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if(!canImport || !file || busy) return;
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
      setImported(await api.importSkill(markdown));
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
        {canImport ? <form className="stack skill-import-form" onSubmit={submit} aria-busy={busy}>
          <label htmlFor="skill-file">{t("选择 Markdown 技能文件")}</label>
          <input id="skill-file" className="field" ref={input} type="file" accept=".md,text/markdown"
            disabled={busy} onChange={event=>{
              setFile(event.target.files?.[0] ?? null);
              setImported(null);
            }}/>
          <button className="primary" type="submit" disabled={!file || busy}>
            {t(busy?"正在导入…":"导入技能")}
          </button>
        </form> : <p className="muted">{t("导入技能需要管理员权限。")}</p>}
        {imported && <div className="skill-import-result" role="status">
          <p>{t("已导入技能「{0}」。",imported.name)}</p>
          {imported.description && <p>{imported.description}</p>}
          <p className="muted">{t("要让 Agent 使用该技能，请将技能名添加到 Agent 的 skill_names。")}</p>
        </div>}
      </div>
    </section>
  </div>;
}
