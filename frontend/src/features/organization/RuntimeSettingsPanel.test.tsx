import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  runtimeSettings: vi.fn(async () => ({
    enabled: true,
    items: [
      {
        key:"context_max_chars",label:"上下文预算（字符）",
        description:"单次请求可装入上下文的字符预算。",value_type:"int",
        minimum:1000,maximum:2000000,has_value:true,source:"tenant",
        updated_by:"key:test",updated_at:"2026-12-03T00:00:00Z",created_at:"2026-12-03T00:00:00Z",
      },
      {
        key:"model_timeout_seconds",label:"模型调用超时（秒）",
        description:"模型调用超时。",value_type:"float",
        minimum:1,maximum:600,has_value:false,source:"default",
        updated_by:null,updated_at:null,created_at:null,
      },
    ],
  })),
  runtimeSettingsEffective: vi.fn(async () => ({
    items:[
      {key:"context_max_chars",value:64000,source:"tenant"},
      {key:"model_timeout_seconds",value:60,source:"default"},
    ],
  })),
  saveRuntimeSetting: vi.fn(async () => ({})),
  clearRuntimeSetting: vi.fn(async () => undefined),
  preferences: vi.fn(async () => ({preferences:{}})),
  savePreferences: vi.fn(async () => ({preferences:{}})),
}));

vi.mock("../../api", () => ({
  ApiError: class extends Error { status=0; },
  api: {
    runtimeSettings: mocks.runtimeSettings,
    runtimeSettingsEffective: mocks.runtimeSettingsEffective,
    saveRuntimeSetting: mocks.saveRuntimeSetting,
    clearRuntimeSetting: mocks.clearRuntimeSetting,
    preferences: mocks.preferences,
    savePreferences: mocks.savePreferences,
  },
  readCsrfToken: () => "",
  tokenStore: {get:()=>"",set:()=>undefined},
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {RuntimeSettingsPanel} from "./RuntimeSettingsPanel";

const roots:Root[]=[];

async function render(canManage:boolean):Promise<HTMLElement> {
  const container=document.createElement("div");
  document.body.appendChild(container);
  const root=createRoot(container);
  roots.push(root);
  await act(async()=>{
    root.render(<PreferencesProvider>
      <RuntimeSettingsPanel canManage={canManage} onError={()=>undefined}/>
    </PreferencesProvider>);
  });
  return container;
}

beforeEach(()=>{
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;
  localStorage.clear();
  localStorage.setItem("agent-platform.theme","light");
  vi.stubGlobal("matchMedia",()=>({
    matches:false,addEventListener:()=>undefined,removeEventListener:()=>undefined,
  }));
  mocks.runtimeSettings.mockClear();
  mocks.runtimeSettingsEffective.mockClear();
});

afterEach(()=>{
  for(const root of roots.splice(0)) {
    act(()=>root.unmount());
  }
  document.body.innerHTML="";
});

describe("运行时配置面板",()=>{
  it("按接口数据渲染键、生效值与来源",async()=>{
    const container=await render(true);
    const html=container.innerHTML;
    expect(html).toContain("上下文预算（字符）");
    expect(html).toContain("context_max_chars");
    expect(html).toContain("64000");
    expect(html).toContain("租户覆盖");
    expect(html).toContain("已覆盖");
    expect(html).toContain("模型调用超时（秒）");
    expect(html).toContain("默认值");
  });

  it("只读角色没有编辑动作",async()=>{
    const container=await render(false);
    expect(container.innerHTML).toContain("当前角色只能查看");
    // 动作按钮保留在表里（便于理解能做什么），但只读角色下全部禁用。
    const actions=[...container.querySelectorAll("button")]
      .filter((item)=>item.textContent==="编辑"||item.textContent==="清除");
    expect(actions.length).toBeGreaterThan(0);
    expect(actions.every((item)=>item.hasAttribute("disabled"))).toBe(true);
  });
});
