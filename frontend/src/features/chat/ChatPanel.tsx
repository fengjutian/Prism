import {Button, Empty, List, Segmented, Typography} from "antd";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent,Conversation,Message} from "../../types";
import {ChatComposer} from "./ChatComposer";

interface ChatPanelProps {
  activeAgent:Agent|null;
  conversations:Conversation[];
  conversation:Conversation|null;
  messages:Message[];
  input:string;
  busy:boolean;
  pendingText:string;
  streamText:string;
  streamTools:string[];
  addConversation:()=>Promise<void>;
  openConversation:(conversation:Conversation)=>void;
  forkCurrent:()=>void;
  changeMode:(mode:"ask"|"plan"|"craft")=>void;
  setInput:(value:string)=>void;
  send:(files?:readonly File[])=>Promise<boolean>;
}

export function ChatPanel({
  activeAgent,conversations,conversation,messages,input,busy,pendingText,streamText,
  streamTools,addConversation,openConversation,forkCurrent,changeMode,setInput,send,
}:ChatPanelProps) {
  const {t}=usePreferences();
  return <div className="layout">
    <section className="sessions">
      <Typography.Title level={5}>{t("会话")}</Typography.Title>
      <List dataSource={conversations} split={false}
        locale={{emptyText:<Typography.Text type="secondary">{t("还没有会话")}</Typography.Text>}}
        renderItem={(item)=><List.Item
          className={`session ${conversation?.id===item.id?"active":""}`}
          onClick={()=>openConversation(item)}>
          <Typography.Text ellipsis>{item.title}</Typography.Text>
        </List.Item>}/>
    </section>
    <section className="chat">
      {!conversation
        ? <div className="welcome">
          <div>✳</div>
          <h2>{t("让 Agent 开始工作")}</h2>
          <p>{t("创建或选择会话，然后输入第一个任务。")}</p>
          {activeAgent&&<Button type="primary" onClick={()=>void addConversation()}>{t("创建会话")}</Button>}
        </div>
        : <>
          <div className="chat-head">
            <div><b>{conversation.title}</b>
              <small>{activeAgent?.name} · {activeAgent?.model}</small></div>
            <div className="chat-actions">
              <Button size="small" onClick={forkCurrent} title={t("复制整个会话到新分支")}>
                {t("分叉")}
              </Button>
              <Segmented className="mode-seg" size="small"
                value={conversation.mode}
                onChange={(value)=>changeMode(value as "ask"|"plan"|"craft")}
                options={[
                  {value:"ask",label:t("ask")},
                  {value:"plan",label:t("plan")},
                  {value:"craft",label:t("craft")},
                ]}/>
            </div>
          </div>
          <div className="messages">
            {messages.map(item=><div key={item.id} className={`message ${item.role}`}>
              <label>{item.role==="user"?t("你"):activeAgent?.name ?? "Agent"}</label>
              <p>{item.content}</p>
            </div>)}
            {busy&&<>
              <div className="message user"><label>{t("你")}</label><p>{pendingText}</p></div>
              <div className="message assistant">
                <label>{activeAgent?.name ?? "Agent"}</label>
                <p>{streamText||"…"}</p>
                {streamTools.length>0&&<small className="muted">{t("工具：")}{streamTools.join(" → ")}</small>}
              </div>
            </>}
            {!messages.length&&!busy&&<Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t("输入第一条任务开始对话。")}/>}
          </div>
          <ChatComposer key={conversation.id} input={input} busy={busy} setInput={setInput}
            supportsImages={activeAgent?.supports_image_input===true}
            send={send} addConversation={addConversation}/>
        </>}
    </section>
  </div>;
}
