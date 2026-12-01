import type {Agent,Conversation,Message} from "../../types";

interface ChatPanelProps {
  activeAgent: Agent | null;
  conversations: Conversation[];
  conversation: Conversation | null;
  messages: Message[];
  input: string;
  busy: boolean;
  pendingText: string;
  streamText: string;
  streamTools: string[];
  addConversation: () => void;
  openConversation: (conversation: Conversation) => void;
  forkCurrent: () => void;
  changeMode: (mode: "ask" | "plan" | "craft") => void;
  setInput: (value: string) => void;
  send: () => void;
}

export function ChatPanel({
  activeAgent, conversations, conversation, messages, input, busy, pendingText, streamText,
  streamTools, addConversation, openConversation, forkCurrent, changeMode, setInput, send,
}: ChatPanelProps) {
 return <div className="layout">
    <section className="sessions">
     <h3>会话</h3>
     {!conversations.length&&<p className="muted">还没有会话</p>}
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
          <div className="chat-actions">
           <button className="ghost" onClick={forkCurrent} title="复制整个会话到新分支">分叉</button>
           <div className="mode-switch" title="Ask 只读问答 · Plan 先出计划 · Craft 直接执行">
           {(["ask","plan","craft"] as const).map(item=>(
            <button key={item} className={conversation.mode===item?"active":""}
             aria-pressed={conversation.mode===item}
             onClick={()=>changeMode(item)}>{item}</button>
           ))}
          </div>
          </div>
         </div>
         <div className="messages">
          {messages.map(item=><div key={item.id} className={`message ${item.role}`}>
           <label>{item.role==="user"?"你":activeAgent?.name ?? "Agent"}</label>
           <p>{item.content}</p>
          </div>)}
          {busy&&<>
           <div className="message user"><label>你</label><p>{pendingText}</p></div>
           <div className="message assistant">
            <label>{activeAgent?.name ?? "Agent"}</label>
            <p>{streamText||"…"}</p>
            {streamTools.length>0&&<small className="muted">工具：{streamTools.join(" → ")}</small>}
           </div>
          </>}
         </div>
         <div className="composer">
          <textarea aria-label="消息" value={input} onChange={e=>setInput(e.target.value)}
           onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();send();}}}
           placeholder="描述你希望 Agent 完成的任务…"/>
          <div>
           <small>Enter 发送 · Shift + Enter 换行</small>
           <button className="primary" disabled={busy||!input.trim()} onClick={send}>{busy?"处理中…":"发送 ↑"}</button>
          </div>
         </div>
        </>
     }
    </section>
   </div>;
}
