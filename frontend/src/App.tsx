import {useCallback,useEffect,useMemo,useRef,useState} from "react";
import {ApiError,api,keyStore,resumeRunStream,sendMessageStream} from "./api";
import {ApprovalPanel,AgentsPanel,ArtifactPanel,AuditPanel,CronPanel,KnowledgePanel,MemoryPanel,RunsPanel,SearchPanel,SkillsPanel,SlashMenu,slashHelpText,ToolsPanel,OrganizationPanel,UsagePanel} from "./panels";
import type {Agent,Conversation,Me,Message,MessageAttachment,SearchHit,SlashCommand} from "./types";
import {splitMessageLines} from "./types";

type View = "chat" | "agents" | "skills" | "tools" | "runs" | "audit" | "org" | "cron" | "approvals" | "memory" | "knowledge" | "usage" | "artifacts" | "search";

/** 一条命令执行后的结果卡片。它不是会话消息——命令结果不该混进对话记录。 */
type CommandNote={id:string;title:string;content:string;command:string};

export default function App(){
 const [apiKey,setApiKey]=useState(()=>keyStore.get());
 const [keyDraft,setKeyDraft]=useState("");
 const [view,setView]=useState<View>("chat");
 const [me,setMe]=useState<Me|null>(null);
 const [agents,setAgents]=useState<Agent[]>([]);
 const [agent,setAgent]=useState<Agent|null>(null);
 const [conversations,setConversations]=useState<Conversation[]>([]);
 const [conversation,setConversation]=useState<Conversation|null>(null);
 const [messages,setMessages]=useState<Message[]>([]);
 const [input,setInput]=useState("");
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState("");
 // 流式输出的临时状态：完成时会替换为真实消息
 const [pendingText,setPendingText]=useState("");
 const [streamText,setStreamText]=useState("");
 const [streamTools,setStreamTools]=useState<string[]>([]);
 // 执行器日志：容器还在跑的时候一行行到
 const [streamLogs,setStreamLogs]=useState<{tool:string;stream:string;text:string}[]>([]);
 // 附件：已上传但还没随消息发出的（待发），以及已挂到某条消息上的（已发）
 const [pendingFiles,setPendingFiles]=useState<MessageAttachment[]>([]);
 const [sentFiles,setSentFiles]=useState<MessageAttachment[]>([]);
 const [uploading,setUploading]=useState(false);
 const fileInput=useRef<HTMLInputElement|null>(null);
 // 斜杠命令：目录来自服务端（唯一真相源），结果是卡片不是会话消息
 const [slashCommands,setSlashCommands]=useState<SlashCommand[]>([]);
 const [slashActive,setSlashActive]=useState(0);
 const [notes,setNotes]=useState<CommandNote[]>([]);

 /** 401 意味着密钥不可用：清掉本地密钥并回到准入界面。 */
 const handleError=useCallback((err:unknown)=>{
  if(err instanceof ApiError && err.status===401){
   keyStore.set("");
   setApiKey("");
   setMe(null);
   setError("API Key 无效或已停用，请重新输入。");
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

 // 按 message_id 归拢已发附件：消息气泡上要显示「这条消息带了哪些文件」
 const filesByMessage=useMemo(()=>{
  const map=new Map<string,MessageAttachment[]>();
  for(const item of sentFiles){
   if(!item.message_id) continue;
   const list=map.get(item.message_id) ?? [];
   list.push(item);
   map.set(item.message_id,list);
  }
  return map;
 },[sentFiles]);

 useEffect(()=>{
  if(!apiKey) return;
  refresh();
  api.me().then(setMe).catch(handleError);
  api.slashCommands().then(list=>setSlashCommands(list.commands)).catch(handleError);
 },[apiKey,refresh,handleError]);

 useEffect(()=>{
  if(!agent) return;
  setConversation(null);
  setMessages([]);
  api.conversations(agent.id).then(page=>setConversations(page.items)).catch(handleError);
 },[agent?.id,handleError]);

 async function openConversation(target:Conversation){
  setConversation(target);
  setPendingFiles([]);
  // 命令结果属于上一个会话，换会话就清掉
  setNotes([]);
  try{
   const [messages,files]=await Promise.all([api.messages(target.id),api.attachments(target.id)]);
   setMessages(messages.items);
   setSentFiles(files.items);
  }catch(err){handleError(err);}
 }

 /** 从搜索结果跳进会话：先取会话本身，再把侧栏切到它所属的 Agent。 */
 async function openConversationById(conversationId:string){
  try{
   const target=await api.conversation(conversationId);
   if(!agents.some(item=>item.id===target.agent_id)){
    const page=await api.agents();
    setAgents(page.items);
    const found=page.items.find(item=>item.id===target.agent_id);
    if(found) setAgent(found);
   }
   await openConversation(target);
   setView("chat");
  }catch(err){handleError(err);}
 }

 /** 搜索命中往哪儿跳，取决于命中的是哪一类。 */
 function navigateToHit(hit:SearchHit){
  if(hit.kind==="message"||hit.kind==="conversation"){
   const target=hit.conversation_id ?? hit.id;
   void openConversationById(target);
   return;
  }
  if(hit.kind==="agent"){
   const found=agents.find(item=>item.id===hit.id);
   if(found){setAgent(found);setView("chat");}
   return;
  }
  if(hit.kind==="tool"){setView("tools");return;}
  setView("knowledge");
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
   setNotice(`已分叉出「${result.conversation.title}」，复制了 ${result.messages} 条消息`);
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
  const name=prompt("Agent 名称");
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

 /** Agent 被改了（编辑或回滚）：侧栏列表与当前选中的都要跟着更新。 */
 function applyAgentUpdate(updated:Agent){
  setAgents(old=>old.map(item=>item.id===updated.id?updated:item));
  setAgent(current=>current&&current.id===updated.id?updated:current);
 }

 async function addConversation(){
  if(!agent) return;
  try{
   const created=await api.createConversation(agent.id);
   setConversations(old=>[created,...old]);
   await openConversation(created);
  }catch(err){handleError(err);}
 }

 /** 撤掉一个待发附件：服务端那份记录也要删掉，否则会留下没人引用的孤儿行。 */
 async function removePendingFile(file:MessageAttachment){
  if(!conversation) return;
  try{
   await api.deleteAttachment(conversation.id,file.id);
   setPendingFiles(old=>old.filter(item=>item.id!==file.id));
  }catch(err){handleError(err);}
 }

 /** 选文件后立刻上传：服务端解析成纯文本并登记，发消息时只带 id。 */
 async function uploadFiles(files:FileList|null){
  if(!files?.length||!conversation) return;
  setUploading(true);
  setError("");
  try{
   for(const file of Array.from(files)){
    const uploaded=await api.uploadAttachment(conversation.id,file);
    setPendingFiles(old=>[...old,uploaded]);
   }
  }catch(err){handleError(err);}
  finally{setUploading(false); if(fileInput.current) fileInput.current.value="";}
 }

 // ---- 斜杠命令 ----

 /** 输入框里的文本匹配到哪些命令（菜单用）。 */
 const slashMatches=useMemo(()=>{
  const trimmed=input.trimStart();
  if(!trimmed.startsWith("/")) return [];
  const rest=trimmed.slice(1);
  // 已经出现空格＝在填参数了，菜单收起
  if(/\s/.test(rest)) return [];
  const head=rest.toLowerCase();
  if(!head) return slashCommands;
  return slashCommands.filter(item=>
   item.name.startsWith(head)||item.aliases.some(alias=>alias.startsWith(head)));
 },[input,slashCommands]);

 /** 这条文本是不是一条已知命令（发送时判断用）。 */
 function matchCommand(text:string):SlashCommand|null{
  const trimmed=text.trim();
  if(!trimmed.startsWith("/")) return null;
  const head=trimmed.slice(1).split(/\s/)[0].toLowerCase();
  if(!head) return null;
  return slashCommands.find(item=>item.name===head||item.aliases.includes(head))??null;
 }

 function pushNote(title:string,content:string,command:string){
  setNotes(old=>[...old,{id:`note-${Date.now()}-${old.length}`,title,content,command}]);
 }

 /** 从菜单里选中一条命令：填进输入框，由用户按下回车执行。 */
 function applySlash(spec:SlashCommand){
  setInput(spec.command+" ");
  setSlashActive(0);
 }

 /** 客户端命令：在浏览器里就地执行，不回服务端。 */
 async function runClientCommand(spec:SlashCommand,args:string){
  switch(spec.handler){
   case "help":
    pushNote("可用命令",slashHelpText(slashCommands),spec.command);
    break;
   case "new_chat":
    await addConversation();
    break;
   case "switch_mode":{
    const mode=args.trim().toLowerCase();
    // 逐个比较而不是 includes：这样 TS 能把 mode 收窄成字面量类型
    if(mode!=="ask"&&mode!=="plan"&&mode!=="craft"){
     pushNote("用法",`${spec.usage}\n可选：ask / plan / craft`,spec.command);
     break;
    }
    await changeMode(mode);
    pushNote("模式已切换",`当前模式：${mode}`,spec.command);
    break;
   }
   case "goto_agents": setView("agents"); setNotice("已打开 Agent 管理"); break;
   case "goto_skills": setView("skills"); setNotice("已打开技能管理"); break;
   case "goto_audit": setView("audit"); setNotice("已打开审计视图"); break;
   case "goto_usage": setView("usage"); setNotice("已打开用量报表"); break;
  }
 }

 /** 执行一条命令。服务端命令回服务端取数据，客户端命令就地做。 */
 async function runSlash(spec:SlashCommand,text:string){
  const args=text.trim().split(/\s+/).slice(1).join(" ");
  if(spec.action==="client"){
   await runClientCommand(spec,args);
   return;
  }
  setBusy(true);
  try{
   const result=await api.slashExecute(spec.name,conversation?.id,args);
   pushNote(result.title,result.content,result.command);
  }catch(err){handleError(err);}
  finally{setBusy(false);}
 }

 async function send(){
  if(!conversation||!input.trim()||busy) return;
  const text=input.trim();
  // 斜杠命令不走对话：要么本地执行，要么回服务端取数据，都不发给模型
  const spec=matchCommand(text);
  if(spec){
   setInput("");
   await runSlash(spec,text);
   return;
  }
  const conversationId=conversation.id;
  const attachmentIds=pendingFiles.map(item=>item.id);
  setInput("");
  setBusy(true);
  setError("");
  setPendingText(text);
  setStreamText("");
  setStreamTools([]);
  setStreamLogs([]);

  let runId="";
  let settled=false;
  const applyCompleted=(payload:{user_message:Message;assistant_message:Message})=>{
   settled=true;
   setMessages(old=>[...old,payload.user_message,payload.assistant_message]);
   // 附件已经随这条消息发出去了：清掉待发列表，并刷新已发附件（要拿到 message_id）
   setPendingFiles([]);
   api.attachments(conversationId).then(page=>setSentFiles(page.items)).catch(handleError);
  };

  try{
   await sendMessageStream(conversationId,text,{
    onStarted:id=>{runId=id;},
    onDelta:chunk=>setStreamText(old=>old+chunk),
    onToolCall:tool=>setStreamTools(old=>[...old,tool]),
    onToolResult:(tool,status)=>setStreamTools(old=>[...old,`${tool}:${status}`]),
    onToolLog:(tool,stream,text)=>setStreamLogs(old=>[...old,{tool,stream,text}]),
    onCompleted:applyCompleted,
    onApprovalRequired:(_approvalId,tool)=>{
     setNotice(`工具 ${tool} 需要人工审批，已转到「审批」视图`);
     setView("approvals");
    },
    onError:(code,message)=>{
     settled=true;
     setError(`${code}: ${message}`);
     setInput(text);
    },
   },attachmentIds);
  }catch(err){
   // 网络中断：服务端会把这次运行跑完，用回放接口把最终结果取回来。
   if(runId&&!settled&&!(err instanceof ApiError)){
    setError("连接中断，正在恢复本次运行的结果…");
    try{
     await resumeRunStream(runId,{
      onCompleted:applyCompleted,
      onEnd:(status,reason)=>{
       if(status==="succeeded") setError("");
       else setError(`本次运行未完成：${status}${reason?`（${reason}）`:""}`);
      },
     });
     return;
    }catch(resumeErr){
     handleError(resumeErr);
    }
   }
   handleError(err);
   setInput(text);
  }finally{
   setBusy(false);
   setPendingText("");
   setStreamText("");
   setStreamTools([]);
   setStreamLogs([]);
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
   <header><div><small>WORKSPACE / AUTH</small><h1>需要 API Key</h1></div></header>
   <section className="chat"><div className="welcome">
    <div>⌘</div>
    <h2>输入 API Key 继续</h2>
    <p>后端已默认开启认证。首次启动时，管理密钥会打印在服务日志里（形如 <code>oak_...</code>）。</p>
    <form onSubmit={signIn}>
     <input className="key-input" type="password" value={keyDraft} autoFocus
      onChange={e=>setKeyDraft(e.target.value)} placeholder="oak_..." />
     <button className="primary" type="submit" disabled={!keyDraft.trim()}>进入</button>
    </form>
    {error&&<p className="muted">{error}</p>}
   </div></section>
  </main></div>;
 }

 const activeAgent=agent;
 const title=view==="chat"
  ? (activeAgent?.name ?? "欢迎使用 Agent Platform")
  : view==="search" ? "搜索"
  : view==="agents" ? "Agent 管理"
  : view==="skills" ? "技能"
  : view==="tools" ? "工具与策略"
  : view==="runs" ? "运行与审计"
  : view==="audit" ? "审计"
  : view==="org" ? "组织与成员"
  : view==="cron" ? "定时任务"
  : view==="approvals" ? "人工审批"
  : view==="memory" ? "长期记忆"
  : view==="knowledge" ? "知识库"
  : view==="usage" ? "用量"
 : "产物";

 return <div className="shell">
  <aside className="sidebar">
   <div className="brand"><b>A</b><span><strong>Agent Platform</strong><small>Enterprise Workspace</small></span></div>

   <nav className="nav">
    <button className={view==="chat"?"active":""} onClick={()=>setView("chat")}>对话</button>
    <button className={view==="agents"?"active":""} onClick={()=>setView("agents")}>Agent</button>
    <button className={view==="skills"?"active":""} onClick={()=>setView("skills")}>技能</button>
    <button className={view==="search"?"active":""} onClick={()=>setView("search")}>搜索</button>
    <button className={view==="tools"?"active":""} onClick={()=>setView("tools")}>工具</button>
    <button className={view==="runs"?"active":""} onClick={()=>setView("runs")}>运行</button>
    <button className={view==="audit"?"active":""} onClick={()=>setView("audit")}>审计</button>
    <button className={view==="org"?"active":""} onClick={()=>setView("org")}>组织</button>
          <button className={view==="cron"?"active":""} onClick={()=>setView("cron")}>定时</button>
          <button className={view==="approvals"?"active":""} onClick={()=>setView("approvals")}>审批</button>
          <button className={view==="memory"?"active":""} onClick={()=>setView("memory")}>记忆</button>
          <button className={view==="knowledge"?"active":""} onClick={()=>setView("knowledge")}>知识库</button>
          <button className={view==="usage"?"active":""} onClick={()=>setView("usage")}>用量</button>
          <button className={view==="artifacts"?"active":""} onClick={()=>setView("artifacts")}>产物</button>
   </nav>

   <div className="label">AGENTS <button onClick={addAgent}>＋</button></div>
   {agents.map(item=><button key={item.id} className={`agent ${activeAgent?.id===item.id?"active":""}`}
    onClick={()=>{setAgent(item);setView("chat");}}>
    <i>{item.name[0]?.toUpperCase()}</i>
    <span><strong>{item.name}</strong><small>{item.model}</small></span>
   </button>)}
   {!agents.length&&<p className="muted">点击 + 创建第一个 Agent</p>}

   <footer>
    <span className="role-badge">{me?`${me.role} · ${me.name}`:"—"}</span>
    <button className="link" onClick={signOut}>切换 API Key</button>
   </footer>
  </aside>

  <main>
   <header>
    <div><small>WORKSPACE / {view.toUpperCase()}</small><h1>{title}</h1></div>
    {view==="chat"&&activeAgent&&<button className="primary" onClick={addConversation}>新建会话</button>}
   </header>

   {view==="tools"&&<ToolsPanel agents={agents} me={me} onGotoAudit={()=>setView("audit")} onError={handleError}/>}
   {view==="agents"&&<AgentsPanel agents={agents} me={me} onUpdated={applyAgentUpdate} onError={handleError}/>}
   {view==="skills"&&<SkillsPanel me={me} onError={handleError}/>}
   {view==="audit"&&<AuditPanel onError={handleError}/>}
   {view==="search"&&<SearchPanel onNavigate={navigateToHit} onError={handleError}/>}
   {view==="runs"&&<RunsPanel agents={agents} onError={handleError}/>}
   {view==="org"&&<OrganizationPanel me={me} onError={handleError}/>}
          {view==="cron"&&<CronPanel agents={agents} onError={handleError}/>}
          {view==="approvals"&&<ApprovalPanel onError={handleError}/>}
          {view==="memory"&&<MemoryPanel agents={agents} onError={handleError}/>}
          {view==="knowledge"&&<KnowledgePanel me={me} onError={handleError}/>}
          {view==="usage"&&<UsagePanel onError={handleError}/>}
          {view==="artifacts"&&<ArtifactPanel onError={handleError}/>}

   {view==="chat"&&<div className="layout">
    <section className="sessions">
     <h3>会话</h3>
     <p className="muted">选择会话开始协作</p>
     {conversations.map(item=><button key={item.id} className={`session ${conversation?.id===item.id?"active":""}`}
      onClick={()=>openConversation(item)}>◷　{item.title}</button>)}
    </section>
    <section className="chat">
     {!conversation
      ? <div className="welcome">
         <div>✳</div>
         <h2>让 Agent 开始工作</h2>
         <p>创建或选择会话，然后输入第一个任务。</p>
         {activeAgent&&<button className="primary" onClick={addConversation}>创建会话</button>}
        </div>
      : <>
         <div className="chat-head">
          <div><b>{conversation.title}</b><small>{activeAgent?.name} · {activeAgent?.model}</small></div>
          <button className="ghost" onClick={forkCurrent} title="复制整个会话到新分支">分叉</button>
          <div className="mode-switch" title="Ask 只读问答 · Plan 先出计划 · Craft 直接执行">
           {(["ask","plan","craft"] as const).map(item=>(
            <button key={item} className={conversation.mode===item?"active":""}
             onClick={()=>changeMode(item)}>{item}</button>
           ))}
          </div>
         </div>
         {notes.length>0&&<div className="command-notes">
          {notes.map(note=><div key={note.id} className="command-note">
           <div className="note-head">
            <b>{note.title}</b>
            <small className="muted">{note.command}</small>
            <button className="link" aria-label="关闭"
             onClick={()=>setNotes(old=>old.filter(item=>item.id!==note.id))}>×</button>
           </div>
           <pre>{note.content}</pre>
          </div>)}
         </div>}
         <div className="messages">
          {messages.map(item=>{
           const files=filesByMessage.get(item.id) ?? [];
           return <div key={item.id} className={`message ${item.role}`}>
            <label>{item.role==="user"?"YOU":"AGENT"}</label>
            {files.length>0&&<div className="attach-chips">
             {files.map(file=><span key={file.id} className="chip"
              title={`${file.filename} · ${file.chars} 字符`}>📎 {file.filename}</span>)}
            </div>}
            <p>{splitMessageLines(item.content).map((line,index)=>
             line.kind==="attachment"
              ? <span key={index} className="attach-head">📎 {line.filename}</span>
              : <span key={index}>{line.text}{"\n"}</span>
            )}</p>
           </div>;
          })}
          {busy&&<>
           <div className="message user"><label>YOU</label><p>{pendingText}</p></div>
           {streamLogs.length>0&&<div className="tool-logs">
            {streamLogs.map((item,index)=><div key={index} className={`log-line ${item.stream}`}>
             <b>{item.tool}</b><span>{item.text}</span>
            </div>)}
           </div>}
           <div className="message assistant">
            <label>AGENT</label>
            <p>{streamText||"…"}</p>
            {streamTools.length>0&&<small className="muted">工具：{streamTools.join(" → ")}</small>}
           </div>
          </>}
         </div>
         <div className="composer">
          {pendingFiles.length>0&&<div className="attach-chips pending">
           {pendingFiles.map(file=><span key={file.id} className="chip"
            title={`${file.filename} · ${file.chars} 字符`}>📎 {file.filename}
            <button className="link" aria-label={`移除 ${file.filename}`}
             onClick={()=>removePendingFile(file)}>×</button>
           </span>)}
          </div>}
          <SlashMenu commands={slashMatches} activeIndex={slashActive}
           onPick={applySlash}/>
          <textarea value={input} onChange={e=>{setInput(e.target.value);setSlashActive(0);}}
           onKeyDown={e=>{
            // 菜单开着时，方向键上下选、回车/制表确认、Esc 收起——
            // 这几键不能顺手把消息发出去。
            if(slashMatches.length){
             if(e.key==="ArrowDown"){e.preventDefault();setSlashActive(i=>Math.min(i+1,slashMatches.length-1));return;}
             if(e.key==="ArrowUp"){e.preventDefault();setSlashActive(i=>Math.max(i-1,0));return;}
             // Esc 取消命令：去掉开头的斜杠，剩下的话还能当普通消息发出去。
             // 不清空整条——用户可能已经打了不少字。
             if(e.key==="Escape"){e.preventDefault();setInput(input.replace(/^\s*\//,""));return;}
             if(e.key==="Enter"&&!e.shiftKey){
              e.preventDefault();
              applySlash(slashMatches[slashActive]??slashMatches[0]);
              return;
             }
            }
            if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send();}
           }}
           placeholder="描述你希望 Agent 完成的任务…（输入 / 可以用命令）"/>
          <div>
           <small>Enter 发送 · Shift + Enter 换行</small>
           <span className="composer-actions">
            <input ref={fileInput} type="file" multiple hidden
             onChange={e=>uploadFiles(e.target.files)}
             accept=".txt,.md,.markdown,.csv,.log,.rst,.html,.htm,.pdf,.docx,.xlsx"/>
            <button className="ghost" disabled={busy||uploading||!conversation}
             onClick={()=>fileInput.current?.click()}>{uploading?"上传中…":"📎 附件"}</button>
            <button className="primary" disabled={busy||!input.trim()} onClick={send}>{busy?"处理中…":"发送 ↑"}</button>
           </span>
          </div>
         </div>
        </>
     }
    </section>
   </div>}
  </main>

  {notice&&<div className="notice" role="status">
   <b>提示</b>
   <span>{notice}</span>
   <button className="link" onClick={()=>setNotice("")} aria-label="关闭">×</button>
  </div>}
  {error&&<div className="error" role="alert">
   <b>操作失败</b>
   <span>{error}</span>
   <button className="link" onClick={()=>setError("")} aria-label="关闭">×</button>
  </div>}
 </div>;
}
