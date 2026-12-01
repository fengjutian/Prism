import {useEffect} from "react";
import {useNavigate} from "react-router-dom";
import {ChatPanel} from "../features/chat/ChatPanel";
import {useActiveAgent} from "../stores/workspace";
import {useChat} from "../stores/chat";

export function ChatPage() {
  const navigate=useNavigate();
  const activeAgent=useActiveAgent();
  const conversations=useChat((state)=>state.conversations);
  const conversation=useChat((state)=>state.conversation);
  const messages=useChat((state)=>state.messages);
  const input=useChat((state)=>state.input);
  const busy=useChat((state)=>state.busy);
  const pendingText=useChat((state)=>state.pendingText);
  const streamText=useChat((state)=>state.streamText);
  const streamTools=useChat((state)=>state.streamTools);
  const streamLogs=useChat((state)=>state.streamLogs);
  const loadedAgentId=useChat((state)=>state.loadedAgentId);
  const load=useChat((state)=>state.load);
  const open=useChat((state)=>state.open);
  const create=useChat((state)=>state.create);
  const send=useChat((state)=>state.send);
  const fork=useChat((state)=>state.fork);
  const changeMode=useChat((state)=>state.changeMode);
  const setInput=useChat((state)=>state.setInput);

  useEffect(()=>{
    if(activeAgent && loadedAgentId!==activeAgent.id) void load(activeAgent.id);
  },[activeAgent,loadedAgentId,load]);

  return <ChatPanel
    activeAgent={activeAgent}
    conversations={conversations}
    conversation={conversation}
    messages={messages}
    input={input}
    busy={busy}
    pendingText={pendingText}
    streamText={streamText}
    streamTools={streamTools}
    streamLogs={streamLogs}
    addConversation={create}
    openConversation={(target)=>void open(target)}
    forkCurrent={()=>void fork()}
    changeMode={(mode)=>void changeMode(mode)}
    setInput={setInput}
    send={(files)=>send(files,{onApprovalRequired:()=>navigate("/approvals")})}/>;
}
