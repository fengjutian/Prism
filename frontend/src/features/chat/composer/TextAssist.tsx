import {useState} from "react";
import type {ReactNode} from "react";
import {request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {Button,Input,Modal} from "../../../shared/ui/kit";

export function TextAssist({agentId,conversationId,kind,source,disabled,onApply,icon,className,variant}:{
  agentId:string;
  conversationId?:string;
  kind:"draft"|"title";
  source:string;
  disabled?:boolean;
  onApply:(text:string)=>void|Promise<void>;
  /** 触发器可以按所在位置换样式：标题栏用默认小按钮，输入框工具带用无边框幽灵按钮。 */
  icon?:ReactNode;
  className?:string;
  variant?:"default"|"text";
}){
  const {t}=usePreferences();
  const [open,setOpen]=useState(false);
  const [preview,setPreview]=useState("");
  const [original,setOriginal]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const label=kind==="draft"?t("润色草稿"):t("建议标题");
  async function generate(){
    setOriginal(source);
    setOpen(true);
    setPreview("");
    setError("");
    setBusy(true);
    try{
      const result=await request<{text:string}>(`/agents/${agentId}/text-assist`,{
        method:"POST",
        body:JSON.stringify({kind,conversation_id:conversationId,...(kind==="draft"?{draft:source}:{})}),
      });
      setPreview(result.text);
    }catch(error){setError(String(error));}
    finally{setBusy(false);}
  }
  async function apply(){
    if(source!==original||!preview.trim())return;
    setBusy(true);
    setError("");
    try{await onApply(preview);setOpen(false);}
    catch(error){setError(String(error));}
    finally{setBusy(false);}
  }
  return <>
    <Button size="small" variant={variant} className={className} icon={icon}
      disabled={disabled||busy||(kind==="draft"&&!source.trim())}
      onClick={()=>void generate()}>{label}</Button>
    <Modal title={label} open={open} onCancel={()=>setOpen(false)} footer={null}>
      {busy&&<p role="status">{t("处理中")}</p>}
      {error&&<p role="alert">{error}</p>}
      {preview&&<Input.TextArea aria-label={t("建议预览")} value={preview} rows={kind==="title"?2:6}
        maxLength={kind==="title"?200:16000} disabled={busy} onChange={event=>setPreview(event.target.value)}/>}
      {source!==original&&<p role="status">{t("原文已变化，请重新生成建议。")}</p>}
      <Button disabled={busy} onClick={()=>setOpen(false)}>{t("取消")}</Button>{" "}
      <Button disabled={busy||disabled||!preview.trim()||source!==original} onClick={()=>void apply()}>
        {t("应用建议")}
      </Button>
    </Modal>
  </>;
}
