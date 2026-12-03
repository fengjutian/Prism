/* 临时预览页：只用来肉眼检查对话消息区的排版，跑完即删。 */
import React from "react";
import ReactDOM from "react-dom/client";
import {useLayoutEffect, useRef, useState} from "react";
import {PreferencesProvider} from "./preferences/Preferences";
import {UIApp} from "./shared/ui/kit";
import {ChatMessages} from "./features/chat/ChatMessages";
import type {Agent, Message} from "./types";
import "./styles/style.css";
import "./styles/panels.css";

const agent:Agent = {
  id:"a1",name:"会议纪要助手",description:null,system_prompt:"",model:"local:minimax:MiniMax-M3.1-Flash",
  supports_image_input:false,skill_names:[],created_at:"2026-12-03T06:00:00Z",
  updated_at:"2026-12-03T06:00:00Z",
};

function message(overrides:Partial<Message>):Message {
  return {id:"m1",conversation_id:"c1",role:"assistant",content:"",
    created_at:"2026-12-03T07:21:00Z",...overrides};
}

const messages:Message[] = [
  message({id:"m1",role:"user",content:"南极",created_at:"2026-12-03T07:20:41Z"}),
  message({id:"m2",role:"assistant",created_at:"2026-12-03T07:20:52Z",content:
`请提供与"南极"相关的会议记录。我将整理为：

- **已确认决策**
- **待办事项**（事项、负责人、截止日期）
- **缺失信息**：负责人或截止日期未明确的，统一标记为 **待确认**。

| 事项 | 负责人 | 截止日期 |
| --- | --- | --- |
| 采集站选址 | 小王 | 待确认 |
| 越冬物资清单 | 小李 | 2026-12-20 |

参考 \`docs/features/chat-attachments.md\`，详见 [会议纪要助手](https://example.com/doc)。`}),
  message({id:"m3",role:"user",content:"那把风险也列一下",created_at:"2026-12-03T07:21:10Z"}),
];

/** 临时探针：把关键盒子的坐标打印出来，方便肉眼核对排版。 */
function LayoutProbe() {
  const ref=useRef<HTMLDivElement>(null);
  const [text,setText]=useState("");
  useLayoutEffect(()=>{
    const root=ref.current?.parentElement;
    if(!root) return;
    const box=(node:Element|null)=>{
      if(!node) return "null";
      const b=node.getBoundingClientRect();
      return `x=${Math.round(b.x)} y=${Math.round(b.y)} w=${Math.round(b.width)} h=${Math.round(b.height)}`;
    };
    const rows:string[]=[];
    root.querySelectorAll(".chat-message").forEach((el,index)=>{
      rows.push(`#${index} ${el.className.includes("user")?"用户":"助手"}`);
      rows.push(`  section  ${box(el)}`);
      rows.push(`  avatar   ${box(el.querySelector(".cs-message__avatar"))}`);
      rows.push(`  wrapper  ${box(el.querySelector(".cs-message__content-wrapper"))}`);
      rows.push(`  header   ${box(el.querySelector(".cs-message__header"))}`);
      rows.push(`  content  ${box(el.querySelector(".cs-message__content"))}`);
    });
    setText(rows.join("\n"));
  },[]);
  return <pre ref={ref} style={{position:"fixed",left:0,bottom:0,zIndex:99,background:"#000c",color:"#0f0",fontSize:"11px",margin:0,padding:8,maxHeight:"45vh",overflow:"auto"}}/>;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <PreferencesProvider>
      <UIApp>
        <div style={{height:"100vh",display:"flex",flexDirection:"column",background:"var(--surface)"}}>
          <div className="chat-workspace has-history">
            <section className="chat">
              <div className="chat-head">
                <div><b>新会话</b><small>{agent.name} · {agent.model}</small></div>
              </div>
              <ChatMessages messages={messages} agent={agent} busy={false} pendingText=""
                streamText="" streamTools={[]} streamLogs={[]}/>
            </section>
          </div>
          <LayoutProbe/>
        </div>
      </UIApp>
    </PreferencesProvider>
  </React.StrictMode>,
);
