import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {MemoryRouter} from "react-router-dom";
import {PreferencesProvider} from "../../preferences/Preferences";
import {useWorkspace} from "../../stores/workspace";
import {useAuth} from "../../stores/auth";
import {api} from "../../api";
import type {Agent} from "../../types";

const streamSpy=vi.fn(async()=>{});
vi.mock("../../api",async()=>{
  const actual=await vi.importActual<typeof import("../../api")>("../../api");
  return {...actual,sendMessageStream:(...args:unknown[])=>streamSpy(...args)};
});

const {AgentStudio}=await import("./AgentStudio");

const agent:Agent={
  id:"agent-1",name:"写作助手",description:"",system_prompt:"p",model:"gpt-4o-mini",
  supports_image_input:false,skill_names:[],secret_names:[],
  welcome_message:null,quick_prompts:[],avatar_sha256:null,avatar_content_type:null,
  avatar_updated_at:null,created_at:"2026-01-01T00:00:00Z",updated_at:"2026-01-01T00:00:00Z",
};

const mounted:{root:Root;container:HTMLElement}[]=[];

afterEach(async()=>{
  await act(async()=>{ for(const item of mounted.splice(0)) item.root.unmount(); });
  document.body.innerHTML="";
  streamSpy.mockClear();
});

beforeEach(()=>{
  localStorage.clear();
  localStorage.setItem("agent-platform.theme","light");
  vi.stubGlobal("matchMedia",()=>({matches:false,addEventListener:()=>undefined,removeEventListener:()=>undefined}));
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;
  vi.spyOn(api,"skills").mockResolvedValue({items:[],total:0,limit:50,offset:0});
  vi.spyOn(api,"secrets").mockResolvedValue([]);
  vi.spyOn(api,"enabledModels").mockResolvedValue({models:["gpt-4o-mini"]});
  vi.spyOn(api,"agentTools").mockResolvedValue({items:[],total:0,limit:50,offset:0});
  vi.spyOn(api,"runs").mockResolvedValue({items:[],total:0,limit:50,offset:0});
  vi.spyOn(api,"agentVersions").mockResolvedValue([]);
  vi.spyOn(api,"agentReleases").mockResolvedValue([]);
  vi.spyOn(api,"createConversation").mockResolvedValue({id:"conv-1"} as never);
  useWorkspace.setState({agents:[agent],activeAgentId:agent.id,loading:false,loaded:true});
  // canWrite 来自 me.permissions；没有它，textarea 与发送按钮都是 disabled。
  useAuth.setState({me:{
    key_id:"local:test",name:"test",role:"admin",
    permissions:["read","write:agents","invoke:tools"],
    auth_method:"password",platform_admin:false,system_prompt_max_chars:48000,
  } as never});
});

function typeInto(textarea:HTMLTextAreaElement,text:string) {
  const setter=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")?.set;
  setter?.call(textarea,text);
  textarea.dispatchEvent(new Event("input",{bubbles:true}));
}

async function render():Promise<HTMLElement> {
  const container=document.createElement("div");
  document.body.appendChild(container);
  const root=createRoot(container);
  mounted.push({root,container});
  await act(async()=>{
    root.render(
      <MemoryRouter initialEntries={["/studio"]}>
        <PreferencesProvider><AgentStudio/></PreferencesProvider>
      </MemoryRouter>,
    );
  });
  await act(async()=>{ await new Promise((resolve)=>setTimeout(resolve,0)); });
  return container;
}

/** 预览区里已经出现的用户消息气泡数量。 */
function userBubbles(container:HTMLElement):number {
  return container.querySelectorAll(".studio-message").length;
}

describe("预览发送路径",()=>{
  it("对照：点击发送按钮应该真的发出请求",async()=>{
    const container=await render();
    const textarea=container.querySelector("textarea") as HTMLTextAreaElement;
    await act(async()=>{ typeInto(textarea,"你好"); });

    const buttons=[...container.querySelectorAll("button")] as HTMLButtonElement[];
    const sendButton=buttons.find((button)=>button.textContent?.includes("发送"));
    console.log("[button] 找到发送按钮 =",!!sendButton,"disabled =",sendButton?.disabled);

    await act(async()=>{
      sendButton?.click();
      await new Promise((resolve)=>setTimeout(resolve,0));
    });

    console.log("[button click] stream calls =",streamSpy.mock.calls.length);
    console.log("[button click] bubbles =",userBubbles(container));
    console.log("[button click] textarea.value =",JSON.stringify(textarea.value));
    expect(streamSpy).toHaveBeenCalledTimes(1);
  });

  it("IME 选词确认时按 Enter 不应该发送",async()=>{
    const container=await render();
    const textarea=container.querySelector("textarea") as HTMLTextAreaElement;
    await act(async()=>{ typeInto(textarea,"你好"); });

    await act(async()=>{
      const event=new KeyboardEvent("keydown",{key:"Enter",bubbles:true,cancelable:true});
      Object.defineProperty(event,"isComposing",{value:true});
      textarea.dispatchEvent(event);
      await new Promise((resolve)=>setTimeout(resolve,0));
    });

    console.log("[IME Enter] stream calls =",streamSpy.mock.calls.length);
    console.log("[IME Enter] bubbles =",userBubbles(container));
    console.log("[IME Enter] textarea.value =",JSON.stringify(textarea.value));
    expect(streamSpy).not.toHaveBeenCalled();
  });
});
