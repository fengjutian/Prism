import {Button as ShadButton} from "../../shared/ui/shadcn";
import {useId,useRef,useState} from "react";
import {useNavigate} from "react-router-dom";
import type {KeyboardEvent} from "react";
import {MessageInput} from "@chatscope/chat-ui-kit-react";
import "@chatscope/chat-ui-kit-styles/dist/default/styles.min.css";
import {ArrowUp, Terminal} from "lucide-react";
import {Select} from "../../shared/ui/controls";
import {usePreferences} from "../../preferences/Preferences";
import {useUi} from "../../stores/ui";
import {matchSlashCommand,planSlashCommand,suggestSlashCommands} from "./slashCommands";
import {ComposerAttachments} from "./ComposerAttachments";
import "./composer.css";
import type {Artifact} from "../../types";

interface Props {
  input:string;
  busy:boolean;
  mode:"ask"|"plan"|"craft";
  changeMode:(mode:"ask"|"plan"|"craft")=>void;
  supportsImages:boolean;
  setInput:(value:string)=>void;
  send:(files?:readonly File[])=>Promise<boolean>;
  addConversation:()=>Promise<void>;
  artifacts?:readonly Artifact[];
  removeArtifact?:(id:string)=>void;
}

export function ChatComposer({input,busy,mode,changeMode,supportsImages,setInput,send,addConversation,
  artifacts=[],removeArtifact}:Props) {
  const {t}=usePreferences();
  const navigate=useNavigate();
  const menuId=useId();
  const inputArea=useRef<HTMLDivElement>(null);
  const [menuOpen,setMenuOpen]=useState(false);
  const [selection,setSelection]=useState<number|null>(null);
  const [help,setHelp]=useState(false);
  const [creating,setCreating]=useState(false);
  const [files,setFiles]=useState<File[]>([]);
  const [attachmentError,setAttachmentError]=useState("");
  const disabled=busy||creating;
  const hasAttachments=files.length>0||artifacts.length>0;
  const suggestions=menuOpen&&!disabled&&!hasAttachments ? suggestSlashCommands(input) : [];

  async function submit(value=input) {
    if(disabled||(!value.trim()&&!hasAttachments)) return;
    const command=hasAttachments ? undefined : matchSlashCommand(value);
    setMenuOpen(false);
    setSelection(null);
    // 服务端命令交给 send() 执行并渲染结果卡片；这里只处理纯前端命令。
    if(!command||command.action!=="client") {
      setHelp(false);
      setAttachmentError("");
      if(await send(files)) setFiles([]);
      return;
    }
    setInput("");
    inputArea.current?.querySelector<HTMLElement>("[contenteditable]")?.focus();
    // 客户端命令的去处在 planSlashCommand 里算好：这里只负责执行。
    const plan=planSlashCommand(value);
    if(!plan) return;
    switch(plan.kind) {
      case "help":
        setHelp(true);
        break;
      case "new":
        setCreating(true);
        try { await addConversation(); }
        finally { setCreating(false); }
        break;
      case "mode":
        changeMode(plan.mode);
        break;
      case "navigate":
        navigate(plan.path);
        break;
      case "invalid":
        useUi.getState().setError(t(plan.message));
        break;
    }
  }

  function handleKey(event:KeyboardEvent<HTMLDivElement>) {
    if(event.nativeEvent.isComposing) return;
    if(event.key==="Escape") {
      setMenuOpen(false);
      setSelection(null);
      setHelp(false);
    } else if(suggestions.length&&(event.key==="ArrowDown"||event.key==="ArrowUp")) {
      event.preventDefault();
      const step=event.key==="ArrowDown" ? 1 : -1;
      setSelection(current=>current===null
        ? (step===1 ? 0 : suggestions.length-1)
        : (current+step+suggestions.length)%suggestions.length);
    } else if(event.key==="Enter"&&!event.shiftKey) {
      event.preventDefault();
      void submit((selection!==null&&suggestions[selection]?.name)||input);
    }
  }

  return <div className="composer" onBlur={event=>{
    if(!event.currentTarget.contains(event.relatedTarget)){
      setMenuOpen(false);
      setSelection(null);
    }
  }}>
    {(help||suggestions.length>0)&&<section className="slash-menu" id={menuId} aria-label={t("斜杠命令")}>
      <ul>{(suggestions.length ? suggestions : suggestSlashCommands("/")).map((command,index)=>
        <li key={command.name}>
          <ShadButton type="button" className={suggestions.length&&selection===index?"selected":undefined}
            disabled={disabled} onClick={()=>void submit(command.name)}>
            <code>{command.name}</code><span>{t(command.description)}</span>
          </ShadButton>
        </li>)}</ul>
    </section>}
    <div ref={inputArea} onFocus={()=>setMenuOpen(true)} onKeyDownCapture={handleKey}
      role="group" aria-label={t("消息")} aria-controls={help||suggestions.length ? menuId : undefined}>
      <MessageInput value={input.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll("\n","<br>")}
        placeholder={t("描述你希望 Agent 完成的任务…")}
        sendOnReturnDisabled attachButton={false} sendButton={false}
        onChange={(_html,_text,plainText)=>{
          setInput(plainText);
          setMenuOpen(true);
          setSelection(null);
          setHelp(false);
        }}/>
    </div>
    {attachmentError&&<p className="no" role="alert">{attachmentError}</p>}
    {artifacts.length>0&&<ul aria-label={t("产物")}>
      {artifacts.map(item=><li key={item.id}>
        {item.path}{" "}
        <ShadButton type="button" disabled={disabled}
          aria-label={t("移除附件 {0}",item.path)}
          onClick={()=>removeArtifact?.(item.id)}>{t("移除")}</ShadButton>
      </li>)}
    </ul>}
    <div className="composer-footer">
      <ComposerAttachments files={files} disabled={disabled} supportsImages={supportsImages} onChange={next=>{
      setFiles(next);
      setHelp(false);
      setSelection(null);
      setAttachmentError("");
      }} onError={setAttachmentError}/>
      <div className="composer-tools">
        <Select label={t("运行模式")} value={mode} disabled={disabled} popupClassName="composer-mode-popup"
          options={[{value:"ask",label:t("ask")},{value:"plan",label:t("plan")},{value:"craft",label:t("craft")}]}
          onChange={(value)=>{ if(value==="ask"||value==="plan"||value==="craft") changeMode(value); }}/>
        <ShadButton type="button" className="composer-attachment-button" disabled={disabled||files.length>0}
          aria-label={t("斜杠命令")} aria-expanded={help||suggestions.length>0}
          aria-controls={help||suggestions.length>0?menuId:undefined}
          onClick={()=>{setHelp(!help);setMenuOpen(false);setSelection(null);}}>
          <Terminal size={16} aria-hidden="true"/>{t("斜杠命令")}
        </ShadButton>
      </div>
        <ShadButton type="button" className="primary composer-send"
          title={t("Enter 发送 · Shift + Enter 换行")}
          aria-label={busy?t("处理中…"):creating?t("正在创建会话…"):t("发送 ↑")}
          disabled={disabled||(!input.trim()&&!hasAttachments)}
          onClick={()=>void submit()}><ArrowUp size={18} strokeWidth={2} aria-hidden="true"/></ShadButton>
    </div>
  </div>;
}
