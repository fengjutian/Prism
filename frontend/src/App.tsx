import {PreferenceControls} from "./preferences/PreferenceControls";
import {usePreferences} from "./preferences/Preferences";
import {useCallback,useEffect,useRef,useState} from "react";
import {ApiError,api,keyStore,resumeRunStream,sendMessageStream,type SearchHit} from "./api";
import {ChatPanel} from "./features/chat/ChatPanel";
import {ToolsPanel} from "./features/tools/ToolsPanel";
import {RunsPanel} from "./features/runs/RunsPanel";
import {OrganizationPanel} from "./features/organization/OrganizationPanel";
import {CronPanel} from "./features/cron/CronPanel";
import {ApprovalPanel} from "./features/approvals/ApprovalPanel";
import {MemoryPanel} from "./features/memory/MemoryPanel";
import {SkillsPanel} from "./features/skills/SkillsPanel";
import {SearchPanel} from "./features/search/SearchPanel";
import {KnowledgePanel,type DocumentFocus} from "./features/knowledge/KnowledgePanel";
import {UsagePanel} from "./features/usage/UsagePanel";
import {ArtifactPanel} from "./features/artifact-center/ArtifactPanel";
import type {Agent,Artifact,Conversation,Me,Memory,Message} from "./types";

import {WorkspaceShell,type View} from "./layout/WorkspaceShell";

export default function App(){
  const {t}=usePreferences();
 const [apiKey,setApiKey]=useState(()=>keyStore.get());
 const [keyDraft,setKeyDraft]=useState("");
 const [view,setView]=useState<View>("chat");
 const [me,setMe]=useState<Me|null>(null);
 const [agents,setAgents]=useState<Agent[]>([]);
 const [agent,setAgent]=useState<Agent|null>(null);
 const [conversations,setConversations]=useState<Conversation[]>([]);
 const [conversation,setConversation]=useState<Conversation|null>(null);
 const [messages,setMessages]=useState<Message[]>([]);
 const [memoryFocus,setMemoryFocus]=useState<Memory|null>(null);
 const [documentFocus,setDocumentFocus]=useState<DocumentFocus|null>(null);
 const [artifactFocus,setArtifactFocus]=useState<Artifact|null>(null);
 const [input,setInput]=useState("");
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState("");
 // 流式输出的临时状态：完成时会替换为真实消息
 const [pendingText,setPendingText]=useState("");
 const [streamText,setStreamText]=useState("");
 const [streamTools,setStreamTools]=useState<string[]>([]);
 const pendingSearchConversation=useRef<Conversation|null>(null);
 const messageLoad=useRef(0);

 /** 401 意味着密钥不可用：清掉本地密钥并回到准入界面。 */
 const handleError=useCallback((err:unknown)=>{
  if(err instanceof ApiError && err.status===401){
   keyStore.set("");
   setApiKey("");
   setMe(null);
   setMemoryFocus(null);
   setDocumentFocus(null);
   setArtifactFocus(null);
   setError(t("API Key 无效或已停用，请重新输入。"));
   return;
  }
  setError(err instanceof Error ? err.message : String(err));
 },[]);

 const refresh=useCallback(async()=>{
  try{
   const page=await api.agents();
   setAgents(page.items);
   setAgent(current=>current ?? page.items[0] ?? null);
  }catch(err){handleError(err);}
 },[handleError]);

 useEffect(()=>{
  if(!apiKey) return;
  refresh();
  api.me().then(setMe).catch(handleError);
 },[apiKey,refresh,handleError]);

 const openConversation=useCallback(async(target:Conversation)=>{
  const load=++messageLoad.current;
  setConversation(target);
  setMessages([]);
  try{
   const page=await api.messages(target.id);
   if(load===messageLoad.current) setMessages(page.items);
  }catch(err){if(load===messageLoad.current) handleError(err);}
 },[handleError]);

 useEffect(()=>{
  if(!agent) return;
  let stale=false;
  const target=pendingSearchConversation.current;
  pendingSearchConversation.current=null;
  if(target?.agent_id===agent.id) {
   void openConversation(target);
   setConversations([target]);
  } else {
   ++messageLoad.current;
   setConversation(null);
   setMessages([]);
   setConversations([]);
  }
  api.conversations(agent.id).then(page=>{
   if(stale) return;
   setConversations(target?.agent_id===agent.id && !page.items.some(item=>item.id===target.id)
    ? [target,...page.items] : page.items);
  }).catch(err=>{if(!stale) handleError(err);});
  return ()=>{stale=true;};
 },[agent?.id,handleError,openConversation]);

 async function openSearchResult(hit:SearchHit){
  const key=keyStore.get();
  if(hit.kind==="artifact"){
   const artifact=await api.artifact(hit.id);
   if(key!==keyStore.get()) return;
   setArtifactFocus(artifact);
   setView("artifacts");
   return;
  }
  if(hit.kind==="memory"){
   const memory=await api.memory(hit.id);
   if(key!==keyStore.get()) return;
   setMemoryFocus(memory);
   setView("memory");
   return;
  }
  if(hit.kind==="document"&&hit.knowledge_base_id){
   const [base,document]=await Promise.all([
    api.knowledgeBase(hit.knowledge_base_id),
    api.knowledgeDocument(hit.knowledge_base_id,hit.id),
   ]);
   if(key!==keyStore.get()) return;
   setDocumentFocus({base,document,excerpt:hit.excerpt});
   setView("knowledge");
   return;
  }
  if(!hit.agent_id) return;
  if(busy) throw new Error(t("请等当前回复结束后再打开搜索结果。"));
  const [targetAgent,targetConversation]=await Promise.all([
   api.agent(hit.agent_id),
   hit.conversation_id ? api.conversation(hit.conversation_id) : null,
  ]);
  setAgents(current=>current.some(item=>item.id===targetAgent.id) ? current : [...current,targetAgent]);
  if(targetAgent.id!==agent?.id){
   pendingSearchConversation.current=targetConversation;
   setAgent(targetAgent);
  } else if(targetConversation){
   setConversations(current=>current.some(item=>item.id===targetConversation.id)
    ? current : [targetConversation,...current]);
   void openConversation(targetConversation);
  }
  setView("chat");
 }

 /** 切换会话模式：写回服务端，保证刷新后仍是同一模式。 */
 /** 从当前会话整段分叉出一个新分支，用于试另一条走法。 */
 async function forkCurrent(){
  if(!conversation) return;
  try{
   const result = await api.forkConversation(conversation.id);
   const page = await api.conversations(conversation.agent_id);
   setConversations(page.items);
   await openConversation(result.conversation);
   setNotice(t("已分叉出「{0}」，复制了 {1} 条消息", result.conversation.title, result.messages));
  }catch(err){handleError(err);}
 }

 async function changeMode(mode:"ask"|"plan"|"craft"){
  if(!conversation||conversation.mode===mode) return;
  try{
   const updated=await api.updateConversation(conversation.id,{mode});
   setConversation(updated);
   setConversations(old=>old.map(item=>item.id===updated.id?updated:item));
  }catch(err){handleError(err);}
 }

 async function addAgent(){
  const name=prompt(t("Agent 名称"));
  if(!name?.trim()) return;
  try{
   const created=await api.createAgent({
    name:name.trim(),
    description:"AI assistant",
    system_prompt:"You are a helpful assistant. Answer in Chinese unless asked otherwise.",
    model:"gpt-4o-mini",
   });
   const page=await api.agents();
   setAgents(page.items);
   setAgent(created);
   setView("chat");
  }catch(err){handleError(err);}
 }

 async function addConversation(){
  if(!agent) return;
  try{
   const created=await api.createConversation(agent.id);
   setConversations(old=>[created,...old]);
   await openConversation(created);
  }catch(err){handleError(err);}
 }

 async function send(files:readonly File[]=[]){
  if(!conversation||(!input.trim()&&!files.length)||busy) return false;
  const text=input.trim();
  const conversationId=conversation.id;
  setInput("");
  setBusy(true);
  setError("");
  setPendingText([text,...files.map(file=>file.name)].filter(Boolean).join("\n"));
  setStreamText("");
  setStreamTools([]);

  let runId="";
  let settled=false;
  let failed=false;
  const applyCompleted=(payload:{user_message:Message;assistant_message:Message})=>{
   settled=true;
   setMessages(old=>[...old,payload.user_message,payload.assistant_message]);
  };

  try{
   await sendMessageStream(conversationId,text,{
    onStarted:id=>{runId=id;},
    onDelta:chunk=>setStreamText(old=>old+chunk),
    onToolCall:tool=>setStreamTools(old=>[...old,tool]),
    onToolResult:(tool,status)=>setStreamTools(old=>[...old,`${tool}:${status}`]),
    onCompleted:applyCompleted,
    onApprovalRequired:(_approvalId,tool)=>{
     setNotice(t("工具 {0} 需要人工审批，已转到「审批」视图", tool));
     setView("approvals");
    },
    onError:(code,message)=>{
     settled=true;
     failed=true;
     setError(`${code}: ${message}`);
     setInput(text);
    },
   },files);
   return !failed;
  }catch(err){
   // 网络中断：服务端会把这次运行跑完，用回放接口把最终结果取回来。
   if(runId&&!settled&&!(err instanceof ApiError)){
    setError(t("连接中断，正在恢复本次运行的结果…"));
    try{
     await resumeRunStream(runId,{
      onCompleted:applyCompleted,
      onEnd:(status,reason)=>{
       if(status==="succeeded") setError("");
       else setError(t("本次运行未完成：{0}{1}", status, reason?`（${reason}）`:""));
      },
     });
     return true;
    }catch(resumeErr){
     handleError(resumeErr);
    }
   }
   handleError(err);
   setInput(text);
   return false;
  }finally{
   setBusy(false);
   setPendingText("");
   setStreamText("");
   setStreamTools([]);
  }
 }

 function signIn(event:React.FormEvent){
  event.preventDefault();
  const key=keyDraft.trim();
  if(!key) return;
  keyStore.set(key);
  setKeyDraft("");
  setError("");
  setApiKey(key);
 }

 function signOut(){
  setMemoryFocus(null);
  setDocumentFocus(null);
  setArtifactFocus(null);
  keyStore.set("");
  setApiKey("");
  setMe(null);
  setAgents([]);
  setAgent(null);
  setConversation(null);
  setMessages([]);
  setView("chat");
 }

 if(!apiKey){
  return <div className="shell"><main>
   <div className="auth-preferences"><PreferenceControls/></div>
   <section className="chat"><div className="welcome">
    <div>⌘</div>
    <h2>{t("输入 API Key 继续")}</h2>
    <p>{t("后端已默认开启认证。首次启动时，管理密钥会打印在服务日志里（形如")} <code>oak_...</code>.</p>
    <form onSubmit={signIn}>
     <input className="key-input" type="password" value={keyDraft} autoFocus
      onChange={e=>setKeyDraft(e.target.value)} placeholder="oak_..." />
     <button className="primary" type="submit" disabled={!keyDraft.trim()}>{t("进入")}</button>
    </form>
    {error&&<p className="muted">{error}</p>}
   </div></section>
  </main></div>;
 }

 const activeAgent=agent;
 return <>
  <WorkspaceShell view={view} agents={agents} activeAgent={activeAgent} me={me}
   onNavigate={next=>{
    if(next!==view) {setMemoryFocus(null);setDocumentFocus(null);setArtifactFocus(null);}
    setView(next);
   }} onAgentSelect={setAgent} onAgentCreate={addAgent} onSignOut={signOut}
   action={view==="chat"&&activeAgent&&<button className="primary" onClick={addConversation}>{t("新建会话")}</button>}>

   {view==="tools"&&<ToolsPanel agents={agents} me={me} onError={handleError}/>}
   {view==="runs"&&<RunsPanel agents={agents} onError={handleError}/>}
   {view==="search"&&<SearchPanel onOpen={openSearchResult} onError={handleError}/>}
   {view==="org"&&<OrganizationPanel me={me} onError={handleError} onRestored={refresh}/>}
          {view==="cron"&&<CronPanel agents={agents} onError={handleError}/>}
          {view==="approvals"&&<ApprovalPanel onError={handleError}/>}
          {view==="memory"&&<MemoryPanel agents={agents} me={me} onError={handleError} initialFocus={memoryFocus}/>}
          {view==="knowledge"&&<KnowledgePanel me={me} onError={handleError} initialFocus={documentFocus}/>}
          {view==="skills"&&<SkillsPanel canManage={me?.permissions.includes("write:skills") ?? false}
            canBind={me?.permissions.includes("write:agents") ?? false}
            onAgentUpdated={updated=>{
             setAgents(current=>current.map(item=>item.id===updated.id ? updated : item));
             setAgent(current=>current?.id===updated.id ? updated : current);
            }} onError={handleError}/>}
          {view==="usage"&&<UsagePanel onError={handleError}/>}
          {view==="artifacts"&&<ArtifactPanel onError={handleError} initialFocus={artifactFocus}/>}

   {view==="chat"&&<ChatPanel
    activeAgent={activeAgent} conversations={conversations} conversation={conversation}
    messages={messages} input={input} busy={busy} pendingText={pendingText}
    streamText={streamText} streamTools={streamTools} addConversation={addConversation}
    openConversation={openConversation} forkCurrent={forkCurrent} changeMode={changeMode}
    setInput={setInput} send={send}/>}
  </WorkspaceShell>

  {notice&&<div className="notice" role="status">
   <b>{t("提示")}</b>
   <span>{notice}</span>
   <button className="link" onClick={()=>setNotice("")} aria-label={t("关闭")}>×</button>
  </div>}
  {error&&<div className="error" role="alert">
   <b>{t("操作失败")}</b>
   <span>{error}</span>
   <button className="link" onClick={()=>setError("")} aria-label={t("关闭")}>×</button>
  </div>}
 </>;
}
