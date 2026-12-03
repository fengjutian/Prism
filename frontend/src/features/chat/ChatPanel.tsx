import {Collapsible as ShadCollapsible, CollapsibleContent as ShadCollapsibleContent,
  CollapsibleTrigger as ShadCollapsibleTrigger, Button as ShadButton} from "../../shared/ui/shadcn";
import {Button, Collapse, Empty, List, Spin, Typography} from "../../shared/ui/kit";
import {Bot, ChevronLeft, ChevronRight, History, ShieldAlert, Sparkles, Wrench} from "lucide-react";
import {useEffect,useState} from "react";
import {Link} from "react-router-dom";
import {usePreferences} from "../../preferences/Preferences";
import {decodeStreamLog, useChat} from "../../stores/chat";
import {useUi} from "../../stores/ui";
import {useAgentsLoading, useWorkspace} from "../../stores/workspace";
import type {Agent,Conversation,Message} from "../../types";
import {ChatComposer} from "./ChatComposer";
import {ToolResultView} from "./toolRenderers";
import {SlashResultCard} from "./SlashResultCard";
import {ConversationHistory} from "./ConversationHistory";
import {loadSlashCatalog} from "./slashCommands";
import "./slash-card.css";
import "./conversation-history.css";
import "./streamlog.css";
import "./chat-workspace.css";

interface ChatPanelProps {
  activeAgent:Agent|null;
  conversations:Conversation[];
  conversation:Conversation|null;
  messages:Message[];
  input:string;
  busy:boolean;
  pendingText:string;
  preparing:boolean;
  mode:"ask"|"plan"|"craft";
  approvalTool:string|null;
  streamText:string;
  streamTools:string[];
  streamLogs:string[];
  addConversation:()=>Promise<void>;
  openConversation:(conversation:Conversation)=>void;
  forkCurrent:()=>void;
  changeMode:(mode:"ask"|"plan"|"craft")=>void;
  setInput:(value:string)=>void;
  send:(files?:readonly File[])=>Promise<boolean>;
}

/** 执行日志：折叠块里按 stdout / stderr 分色显示容器实时输出。 */
function StreamLogBlock({logs}:{logs:string[]}) {
  const {t}=usePreferences();
  return <ShadCollapsible className="stream-log" defaultOpen>
    <ShadCollapsibleTrigger>{t("执行日志")}</ShadCollapsibleTrigger>
    <ShadCollapsibleContent className="stream-log-body">
      {logs.map((entry,index)=>{
        const {stream,tool,text}=decodeStreamLog(entry);
        return <div key={index} className={`stream-log-entry ${stream==="stderr"?"stderr":"stdout"}`}>
          {tool&&<span className="stream-log-tool">{tool}</span>}
          <div className="stream-log-text">{text}</div>
        </div>;
      })}
    </ShadCollapsibleContent>
  </ShadCollapsible>;
}

export function ChatPanel({
  activeAgent,conversations,conversation,messages,input,busy,pendingText,streamText,
  streamTools,streamLogs,addConversation,openConversation,forkCurrent,changeMode,setInput,send,
  preparing,mode,approvalTool,
}:ChatPanelProps) {
  const {t}=usePreferences();
  const agentsLoading=useAgentsLoading();
  const agentsFailed=useWorkspace((state)=>state.loadFailed);
  const loadAgents=useWorkspace((state)=>state.load);
  const messagesLoading=useChat((state)=>state.messagesLoading);
  const messagesFailed=useChat((state)=>state.messagesFailed);
  const [sessionsCollapsed,setSessionsCollapsed]=useState(false);
  const [historyOpen,setHistoryOpen]=useState(false);
  // 工具结果要带完整载荷才能画表格/键值表，摘要串撑不起来，所以直接读 store。
  const streamToolResults=useChat((state)=>state.streamToolResults);
  const slashResults=useChat((state)=>state.slashResults);
  const removeSlashResult=useChat((state)=>state.removeSlashResult);
  const slashRunning=useChat((state)=>state.slashRunning);
  useEffect(()=>{ void loadSlashCatalog(); },[]);
  const hasHistory=conversations.length>0;
  return <div className={`chat-workspace${hasHistory&&!sessionsCollapsed?" has-history":""}`}>
    {hasHistory&&!sessionsCollapsed&&<section className="sessions">
      <div className="sessions-head"><Typography.Title level={5}>{t("会话")}</Typography.Title>
        <Button type="text" size="small" icon={<ChevronLeft size={17}/>} aria-label={t("收起会话列表")}
          title={t("收起会话列表")} onClick={()=>setSessionsCollapsed(true)}/>
      </div>
      <div className="session-list">
        {conversations.map((item)=><ShadButton key={item.id} type="button"
          className={`session ${conversation?.id===item.id?"active":""}`}
          aria-pressed={conversation?.id===item.id}
          onClick={()=>openConversation(item)}>
          <span>{item.title==="New conversation"?t("新会话"):item.title}</span>
        </ShadButton>)}
      </div>
    </section>}
    {hasHistory&&sessionsCollapsed&&<ShadButton type="button" className="sessions-expand"
      aria-label={t("展开会话列表")} title={t("展开会话列表")}
      onClick={()=>setSessionsCollapsed(false)}><ChevronRight size={18}/></ShadButton>}
    <section className="chat">
      {!activeAgent&&agentsLoading ? <div className="welcome"><Spin size="large"/></div>
        : !activeAgent&&agentsFailed ? <div className="welcome">
          <p>{t("Agent 加载失败")}</p>
          <Button onClick={()=>void loadAgents()}>{t("重试")}</Button>
        </div>
        : !conversation
        ? <div className="welcome">
          <span className="chat-start-icon" aria-hidden="true"><Bot size={24} strokeWidth={1.75}/></span>
          <h2>{activeAgent?.name ?? t("还没有 Agent")}</h2>
          {/* 专家的欢迎语与快捷提示：新工作区的默认 Agent 就是专家，
              这两块内容随模板落库（见 expert_meta），这里只负责呈现。 */}
          {activeAgent?.welcome_message&&
            <p className="chat-welcome-message">{activeAgent.welcome_message}</p>}
          {(activeAgent?.quick_prompts?.length ?? 0)>0&&
            <div className="chat-quick-prompts" role="group" aria-label={t("快捷提示")}>
              {activeAgent?.quick_prompts?.map((item,index)=>
                <ShadButton key={`${item.title}-${index}`} type="button" className="chat-quick-prompt"
                  style={item.color ? {background:item.color} : undefined}
                  title={item.prompt}
                  onClick={()=>setInput(item.prompt)}>
                  <Sparkles size={13} aria-hidden="true"/>
                  <span>{item.title}</span>
                </ShadButton>)}
            </div>}
          {activeAgent
            ? <ChatComposer input={input} busy={busy||preparing} setInput={setInput}
                mode={mode} changeMode={changeMode}
                supportsImages={activeAgent.supports_image_input===true}
                send={send} addConversation={addConversation}/>
            : <Link className="primary chat-start-link" to="/agents">{t("Agent 管理")}</Link>}
        </div>
        : <>
          <div className="chat-head">
            <div><b>{conversation.title==="New conversation"?t("新会话"):conversation.title}</b>
              <small>{activeAgent?.name} · {activeAgent?.model}</small></div>
            <div className="chat-actions">
              <Button size="small" icon={<History size={15}/>}
                onClick={()=>setHistoryOpen(true)} title={t("查看会话历史版本")}>
                {t("历史")}
              </Button>
              <Button size="small" onClick={forkCurrent} title={t("复制整个会话到新分支")}>
                {t("分叉")}
              </Button>
            </div>
          </div>
          <div className="messages">
            {messages.map(item=><div key={item.id} className={`message ${item.role}`}>
              <label>{item.role==="user"?t("你"):activeAgent?.name ?? "Agent"}</label>
              <p>{item.content}</p>
            </div>)}
            {slashResults.map((card)=><SlashResultCard key={card.id} card={card}
              onRemove={removeSlashResult}/>)}
            {slashRunning&&<div className="slash-running" role="status">
              {t("正在执行")} {slashRunning}…</div>}
            {busy&&<>
              <div className="message user"><label>{t("你")}</label><p>{pendingText}</p></div>
              <div className="message assistant">
                <label>{activeAgent?.name ?? "Agent"}</label>
                <p>{streamText||"…"}</p>
                {streamTools.length>0&&<ul className="chat-tool-events" aria-label={t("工具调用")}>
                  {streamTools.map((event,index)=><li key={index}><Wrench size={14} aria-hidden="true"/>{event}</li>)}
                </ul>}
                {streamLogs.length>0&&<StreamLogBlock logs={streamLogs}/>}
              </div>
            </>}
            {/* 工具结果**不放在 busy 分支里**：运行一结束 busy 就变 false，
                结果区会跟着消失，用户只能盯着运行中的那一瞬间截图。
                渲染器宿主的价值恰恰在于运行结束后还能回看结果。 */}
            {streamToolResults.length>0&&<div className="tool-results">
              <Typography.Text type="secondary">{t("工具结果")}</Typography.Text>
              <Collapse size="small" ghost items={streamToolResults.map((entry,index)=>({
                key:String(index),
                label:<span>{entry.tool} · {entry.status}</span>,
                children:<ToolResultView tool={entry.tool} status={entry.status}
                  result={entry.result} renderer={entry.renderer}/>,
              }))}/>
            </div>}
            {messagesLoading&&<div className="ui-card-loading"><Spin/></div>}
            {messagesFailed&&<div className="ui-card-loading">
              <Button onClick={()=>openConversation(conversation)}>{t("重试")}</Button>
            </div>}
            {!messages.length&&!busy&&!messagesLoading&&!messagesFailed&&<Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t("输入第一条任务开始对话。")}/>}
          </div>
          {approvalTool!==null&&<div className="chat-approval-note" role="status">
            <ShieldAlert size={18} aria-hidden="true"/>
            <span>{t("等待人工审批")}{approvalTool&&` · ${approvalTool}`}</span>
            <Link to="/approvals">{t("审批")}</Link>
          </div>}
          <ConversationHistory conversationId={conversation.id} open={historyOpen}
            onOpenChange={setHistoryOpen} onRestored={openConversation} onError={(error)=>useUi.getState().handle(error)}/>
          <ChatComposer key={conversation.id} input={input} busy={busy||preparing} setInput={setInput}
            mode={mode} changeMode={changeMode}
            supportsImages={activeAgent?.supports_image_input===true}
            send={send} addConversation={addConversation}/>
        </>}
    </section>
  </div>;
}
