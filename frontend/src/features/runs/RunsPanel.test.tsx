import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {api} from "../../api";
import type {ContextBreakdown,Run,RunEvent} from "../../types";
import {RunsPanel} from "./RunsPanel";

const run:Run={
  id:"run-1", agent_id:"agent-1", conversation_id:"conv-1", key_id:"key-1",
  status:"succeeded", model:"gpt-4o-mini", iterations:1, tool_calls:0,
  prompt_chars:120, answer_chars:42, error_code:null, error_message:null,
  started_at:"2026-01-01T00:00:00Z", finished_at:"2026-01-01T00:00:01Z",
};

/** 字符口径的分解（服务端没开 token 估算时的样子）。 */
function charsOnly():ContextBreakdown {
  return {
    budget_chars:1000, used_chars:120,
    system_chars:60, agent_prompt_chars:40, skills_chars:10, mode_hint_chars:0,
    memory_chars:10, summary_chars:0, history_chars:40, tool_result_chars:0,
    overhead_chars:20, tool_spec_chars:100,
    kept_messages:2, dropped_messages:0, truncated_newest:false,
    system_parts_known:true, over_budget:false, request_chars:220,
  };
}

/** 打开 token 估算后的分解（各分项之和 == 总 token）。 */
function withTokens():ContextBreakdown {
  return {
    ...charsOnly(),
    budget_tokens:313, used_tokens:38, system_tokens:19, agent_prompt_tokens:13,
    skills_tokens:3, mode_hint_tokens:0, memory_tokens:3, summary_tokens:0,
    history_tokens:13, tool_result_tokens:0, overhead_tokens:6,
    tool_spec_tokens:32, request_tokens:70, token_estimated:true, token_source:"chars-3.2",
  };
}

function eventsFor(context:ContextBreakdown):RunEvent[] {
  return [{
    id:"event-1", run_id:run.id, seq:1, type:"model.request",
    payload:{context}, created_at:"2026-01-01T00:00:00Z",
  }];
}

function page<T>(items:T[]):{items:T[];total:number;limit:number;offset:number} {
  return {items,total:items.length,limit:50,offset:0};
}

const mounted:{root:Root;container:HTMLElement}[]=[];

afterEach(async()=>{
  await act(async()=>{
    for(const item of mounted.splice(0)) item.root.unmount();
  });
  document.body.innerHTML="";
});

/**
 * 运行页的上下文分解要等「点开一条运行」才有内容，
 * 所以这里用 jsdom + createRoot 走真实交互（不是服务端渲染）。
 */
async function openRun(context:ContextBreakdown):Promise<HTMLElement> {
  vi.spyOn(api,"runs").mockResolvedValue(page([run]));
  vi.spyOn(api,"runEvents").mockResolvedValue(page(eventsFor(context)));

  const container=document.createElement("div");
  document.body.appendChild(container);
  const root=createRoot(container);
  mounted.push({root,container});
  await act(async()=>{
    root.render(
      <PreferencesProvider>
        <RunsPanel agents={[]} onError={()=>undefined}/>
      </PreferencesProvider>,
    );
  });
  await act(async()=>{ await new Promise((resolve)=>setTimeout(resolve,0)); });

  const item=container.querySelector(".run-item");
  expect(item).toBeTruthy();
  await act(async()=>{
    item?.dispatchEvent(new MouseEvent("click",{bubbles:true}));
    await new Promise((resolve)=>setTimeout(resolve,0));
  });
  return container;
}

beforeEach(()=>{
  localStorage.clear();
  localStorage.setItem("agent-platform.theme","light");
  vi.stubGlobal("matchMedia",()=>({
    matches:false,addEventListener:()=>undefined,removeEventListener:()=>undefined,
  }));
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;
});

describe("运行页的上下文占用分解",()=>{
  it("有 token 估算时给出 token 分项，并标明是估算",async()=>{
    const container=await openRun(withTokens());
    const text=container.textContent ?? "";

    expect(text).toContain("最近一轮上下文");
    expect(text).toContain("220 字符");
    expect(text).toContain("70 token（估算）");
    // token 分项单独成表：system / history / tool_result / overhead / tool_spec
    expect(text).toContain("token 占用（估算）");
    expect(container.innerHTML).toContain("<dd>19</dd>");
    expect(container.innerHTML).toContain("<dd>32</dd>");
  });

  it("缺 token 字段时降级显示「—」，不崩也不编数字",async()=>{
    const container=await openRun(charsOnly());
    const text=container.textContent ?? "";

    // 字符口径照旧
    expect(text).toContain("220 字符");
    // token 侧没有数据：显示「—」，不铺一张全是「—」的表
    expect(text).toContain("— token（估算）");
    expect(text).not.toContain("token 占用（估算）");
  });

  it("没有上下文分解时不渲染分解区块",async()=>{
    vi.spyOn(api,"runs").mockResolvedValue(page([run]));
    vi.spyOn(api,"runEvents").mockResolvedValue(page([{
      id:"event-1", run_id:run.id, seq:1, type:"run.started",
      payload:{}, created_at:"2026-01-01T00:00:00Z",
    }]));

    const container=document.createElement("div");
    document.body.appendChild(container);
    const root=createRoot(container);
    mounted.push({root,container});
    await act(async()=>{
      root.render(
        <PreferencesProvider>
          <RunsPanel agents={[]} onError={()=>undefined}/>
        </PreferencesProvider>,
      );
    });
    await act(async()=>{ await new Promise((resolve)=>setTimeout(resolve,0)); });
    const item=container.querySelector(".run-item");
    await act(async()=>{
      item?.dispatchEvent(new MouseEvent("click",{bubbles:true}));
      await new Promise((resolve)=>setTimeout(resolve,0));
    });

    expect(container.textContent ?? "").not.toContain("最近一轮上下文");
  });
});
