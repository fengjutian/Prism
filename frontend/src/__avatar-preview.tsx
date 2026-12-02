/**
 * 临时验收页：在没有后端的情况下渲染真实组件，验证 DiceBear 头像。
 * 仅用于本地人工验收，不进生产构建。
 */
import {createRoot} from "react-dom/client";
import {useEffect} from "react";
import {DiceAvatar} from "./shared/ui/DiceAvatar";
import {useWorkspace} from "./stores/workspace";
import {useAuth} from "./stores/auth";
import {WorkspaceShell} from "./layout/WorkspaceShell";
import {MemoryRouter} from "react-router-dom";
import {PreferencesProvider} from "./preferences/Preferences";
import "./styles/style.css";
import "./styles/panels.css";

const FAKE_AGENTS = [
  {id: "a1b2c3d4-1111-2222-3333-444455556666", name: "代码审查助手", description: "审查 PR", system_prompt: "", model: "gpt-4o", supports_image_input: false, skill_names: ["git"], created_at: "", updated_at: ""},
  {id: "a1b2c3d4-9999-8888-7777-666655554444", name: "数据分析", description: "看报表", system_prompt: "", model: "claude-3", supports_image_input: true, skill_names: [], created_at: "", updated_at: ""},
  {id: "f0e0d0c0-b0a0-9080-7060-504030201000", name: "运维值班", description: "查日志", system_prompt: "", model: "gpt-4o-mini", supports_image_input: false, skill_names: [], created_at: "", updated_at: ""},
];

function Harness() {
  useEffect(() => {
    useWorkspace.setState({agents: FAKE_AGENTS, activeAgentId: FAKE_AGENTS[0].id, loaded: true});
    useAuth.setState({me: {
      key_id: "k1", name: "关山月", role: "admin",
      permissions: [], auth_method: "api_key", platform_admin: true,
      system_prompt_max_chars: 48000,
    }});
  }, []);
  return <div>
    <div style={{padding:20}}>
      <h3>AgentsPage 列表（38px 方形）</h3>
      <div style={{display:"flex",gap:12}}>
        {FAKE_AGENTS.map((a)=><div key={a.id} className="agent-identity">
          <DiceAvatar seed={a.id} kind="agent" shape="square" size={38} className="agent-identity-avatar"/>
          <div className="agent-identity-text"><strong>{a.name}</strong><small>{a.description}</small></div>
        </div>)}
      </div>
      <h3>侧栏 Agent（29px 方形）+ 用户（30px 圆形）</h3>
      <div style={{display:"flex",gap:12,alignItems:"center"}}>
        {FAKE_AGENTS.map((a)=><DiceAvatar key={a.id} seed={a.id} kind="agent" size={29} shape="square"/>)}
        <DiceAvatar seed="关山月" kind="user" size={30}/>
      </div>
      <h3>同一 Agent 改名后（seed 用 id，脸不变）</h3>
      <div style={{display:"flex",gap:12,alignItems:"center"}}>
        <DiceAvatar seed={FAKE_AGENTS[0].id} kind="agent" size={38} shape="square"/>
        <DiceAvatar seed={FAKE_AGENTS[0].id} kind="agent" size={38} shape="square"/>
        <span>← 两个相同 →</span>
        <DiceAvatar seed="另一个完全不同的-agent-id-xyz" kind="agent" size={38} shape="square"/>
      </div>
    </div>
    <WorkspaceShell><div style={{padding:20}}>正文</div></WorkspaceShell>
  </div>;
}

createRoot(document.getElementById("root")!).render(
  <PreferencesProvider>
    <MemoryRouter><Harness/></MemoryRouter>
  </PreferencesProvider>,
);
