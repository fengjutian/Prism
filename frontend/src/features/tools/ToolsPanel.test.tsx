import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";

const mocks = vi.hoisted(() => ({
  tools: vi.fn(async () => ({items:[],total:0})),
  auditLogs: vi.fn(async () => ({items:[],total:0})),
  auditActions: vi.fn(async () => [] as string[]),
  plugins: vi.fn(async () => [
    {
      name:"weather_card",description:"天气卡片",version:"1.2.0",kind:"tool",
      icon:"🌤️",group:"lifestyle",input_schema:{type:"object"},permissions:["read:text"],
      timeout_seconds:10,read_only:true,requires_approval:false,
      config_fields:[{name:"unit",type:"select",label:"温度单位",required:false,
        default:"celsius",options:["celsius","fahrenheit"],max_length:2000}],
      skills:[],installed:false,ui:{entry:"ui/dist/index.js"},
    },
    {
      name:"writing_coach",description:"写作教练",version:"1.0.0",kind:"skill",
      icon:"✍️",group:"lifestyle",input_schema:{type:"object"},permissions:[],
      timeout_seconds:10,read_only:false,requires_approval:false,
      config_fields:[],skills:["writing-coach"],installed:false,ui:{},
    },
    {
      name:"prompt_guard",description:"危险命令守卫",version:"1.0.0",kind:"hook",
      icon:"🛡️",group:"ops",input_schema:{type:"object"},permissions:[],
      timeout_seconds:3,read_only:false,requires_approval:false,
      config_fields:[],skills:[],installed:false,ui:{},
    },
  ]),
  pluginHooks: vi.fn(async () => ({
    bindings:[],
    available:["prompt_guard"],
  })),
  mcpServers: vi.fn(async () => ({servers:[],source:"none"} as never)),
  mcpMarket: vi.fn(async () => ({entries:[]})),
  agentTools: vi.fn(async () => ({items:[],total:0})),
  marketPlugins: vi.fn(async () => [
    {
      id:"weather_card",name:"weather_card",title:"天气卡片",description:"天气卡片",
      summary:"自带界面的插件示例",version:"1.3.0",kind:"tool",group:"lifestyle",
      author:"平台内置",category:"lifestyle",tags:["weather"],
      icon:"🌤️",permissions:[],read_only:true,renderer:"",ui_entry:"ui/dist/index.js",
      config_fields:[],skills:[],installed:true,installed_version:"1.2.0",
      upgrade_available:true,
    },
  ]),
  registerPlugin: vi.fn(),
  importPluginSkills: vi.fn(async () => ({plugin:"writing_coach",imported:["writing-coach"]})),
  upgradeMarketPlugin: vi.fn(async () => ({})),
  bindPluginHook: vi.fn(async () => ({})),
  unbindPluginHook: vi.fn(async () => undefined),
  pluginConfig: vi.fn(async () => ({tool_name:"weather_card",agent_id:"a1",
    fields:[],config:{}})),
  savePluginConfig: vi.fn(),
  resetPluginConfig: vi.fn(),
  installMarketPlugin: vi.fn(),
  uninstallMarketPlugin: vi.fn(),
  uploadMarketPackage: vi.fn(),
  installMcpServer: vi.fn(),
  uninstallMcpServer: vi.fn(),
  uploadMcpPackage: vi.fn(),
  createPolicyRule: vi.fn(),
  createTool: vi.fn(),
  updateTool: vi.fn(),
  verifyAudit: vi.fn(),
}));

vi.mock("../../api", () => ({
  api: mocks,
  tokenStore: {get: () => "", set: () => undefined},
  readCsrfToken: () => "",
}));

import {PreferencesProvider} from "../../preferences/Preferences";
import {ToolsPanel} from "./ToolsPanel";

const roots:Root[]=[];

const AGENTS=[{id:"a1",name:"测试 Agent"}] as never;
const ME={role:"admin",permissions:["write:tools","write:policy"],platform_admin:true} as never;

async function render():Promise<void> {
  const container=document.createElement("div");
  document.body.appendChild(container);
  const root=createRoot(container);
  roots.push(root);
  await act(async()=>{
    root.render(<PreferencesProvider>
      <ToolsPanel agents={AGENTS} me={ME} onError={()=>undefined}/>
    </PreferencesProvider>);
  });
}

function clickByText(text:string) {
  const button=[...document.querySelectorAll("button")]
    .find((item)=>(item.textContent??"").includes(text));
  expect(button,`找不到按钮：${text}`).toBeTruthy();
  act(()=>{button?.dispatchEvent(new MouseEvent("click",{bubbles:true}));});
}

beforeEach(()=>{
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?:boolean}).IS_REACT_ACT_ENVIRONMENT=true;
  localStorage.clear();
  vi.stubGlobal("matchMedia",()=>({
    matches:false,addEventListener:()=>undefined,removeEventListener:()=>undefined,
  }));
  for(const mock of Object.values(mocks)) mock.mockClear();
});

afterEach(()=>{
  for(const root of roots.splice(0)) act(()=>root.unmount());
  document.body.innerHTML="";
});

describe("插件分区", () => {
  it("显示版本徽标、kind 标签与自带界面标记",async()=>{
    await render();
    const html=document.body.innerHTML;
    expect(html).toContain("v1.2.0");
    expect(html).toContain("v1.0.0");
    expect(html).toContain("技能");
    expect(html).toContain("钩子");
    expect(html).toContain("自带界面");
  });

  it("按 kind 给出不同动作",async()=>{
    await render();
    const html=document.body.innerHTML;
    expect(html).toContain("导入技能");
    expect(html).toContain("配置");
    // tool 插件是「装上」，hook 插件是开关（开关没有文字按钮）
    expect(html).toContain("装上");
  });

  it("市场里标出新版本并给出升级按钮",async()=>{
    await render();
    clickByText("搜索");
    await act(async()=>{await Promise.resolve();});
    const html=document.body.innerHTML;
    expect(mocks.marketPlugins).toHaveBeenCalled();
    expect(html).toContain("已装 v1.2.0");
    expect(html).toContain("有新版本");
    expect(html).toContain("升级");
  });

  it("升级会调用升级接口",async()=>{
    await render();
    clickByText("搜索");
    await act(async()=>{await Promise.resolve();});
    clickByText("升级");
    await act(async()=>{await Promise.resolve();});
    expect(mocks.upgradeMarketPlugin).toHaveBeenCalledWith("weather_card");
  });
});
