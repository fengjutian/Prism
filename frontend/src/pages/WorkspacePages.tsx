import {useEffect,useState} from "react";
import {useSearchParams} from "react-router-dom";
import {MemoryPanel} from "../features/memory/MemoryPanel";
import {ArtifactPanel} from "../features/artifact-center/ArtifactPanel";
import {GitPanel} from "../features/git/GitPanel";
import {KnowledgePanel} from "../features/knowledge/KnowledgePanel";
import type {DocumentFocus} from "../features/knowledge/KnowledgePanel";
import {SkillsPanel} from "../features/skills/SkillsPanel";
import {ToolsPanel} from "../features/tools/ToolsPanel";
import {RunsPanel} from "../features/runs/RunsPanel";
import {CronPanel} from "../features/cron/CronPanel";
import {WorkflowsPanel} from "../features/workflows/WorkflowsPanel";
import {ApprovalPanel} from "../features/approvals/ApprovalPanel";
import {UsagePanel} from "../features/usage/UsagePanel";
import {OrganizationPanel} from "../features/organization/OrganizationPanel";
import {SecretsPanel} from "../features/secrets/SecretsPanel";
import {ChannelsPanel} from "../features/channels/ChannelsPanel";
import {TeamsPanel} from "../features/teams/TeamsPanel";
import {GuardrailsPanel} from "../features/guardrails/GuardrailsPanel";
import {api} from "../api";
import type {Artifact,Memory} from "../types";
import {useAuth} from "../stores/auth";
import {useUi} from "../stores/ui";
import {useWorkspace} from "../stores/workspace";

/** 搜索跳转用 ?focus= / ?base=&doc=&q= 传递焦点，页面负责取数再交给面板。 */
function useFocusParam() {
  const [params]=useSearchParams();
  return params;
}

export function MemoryPage() {
  const params=useFocusParam();
  const focusId=params.get("focus");
  const handleError=useUi((state)=>state.handle);
  const agents=useWorkspace((state)=>state.agents);
  const me=useAuth((state)=>state.me);
  const [focus,setFocus]=useState<Memory|null>(null);

  useEffect(()=>{
    if(!focusId) { setFocus(null); return; }
    let stale=false;
    api.memory(focusId).then((memory)=>{ if(!stale) setFocus(memory); })
      .catch((error)=>{ if(!stale) handleError(error); });
    return ()=>{ stale=true; };
  },[focusId,handleError]);

  return <MemoryPanel agents={agents} me={me} onError={handleError} initialFocus={focus}/>;
}

export function KnowledgePage() {
  const params=useFocusParam();
  const baseId=params.get("base");
  const docId=params.get("doc");
  const excerpt=params.get("q") ?? "";
  const handleError=useUi((state)=>state.handle);
  const me=useAuth((state)=>state.me);
  const [focus,setFocus]=useState<DocumentFocus|null>(null);

  useEffect(()=>{
    if(!baseId || !docId) { setFocus(null); return; }
    let stale=false;
    Promise.all([api.knowledgeBase(baseId),api.knowledgeDocument(baseId,docId)])
      .then(([base,document])=>{ if(!stale) setFocus({base,document,excerpt}); })
      .catch((error)=>{ if(!stale) handleError(error); });
    return ()=>{ stale=true; };
  },[baseId,docId,excerpt,handleError]);

  return <KnowledgePanel me={me} onError={handleError} initialFocus={focus}/>;
}

export function ArtifactsPage() {
  const params=useFocusParam();
  const focusId=params.get("focus");
  const handleError=useUi((state)=>state.handle);
  const [focus,setFocus]=useState<Artifact|null>(null);

  useEffect(()=>{
    if(!focusId) { setFocus(null); return; }
    let stale=false;
    api.artifact(focusId).then((artifact)=>{ if(!stale) setFocus(artifact); })
      .catch((error)=>{ if(!stale) handleError(error); });
    return ()=>{ stale=true; };
  },[focusId,handleError]);

  return <ArtifactPanel onError={handleError} initialFocus={focus}/>;
}

/** 代码仓库：平台划定范围内的仓库操作。没开放 git 能力时面板会说明原因。 */
export function GitPage() {
  const handleError=useUi((state)=>state.handle);
  return <GitPanel onError={handleError}/>;
}

export function SkillsPage() {
  const handleError=useUi((state)=>state.handle);
  const me=useAuth((state)=>state.me);
  const upsert=useWorkspace((state)=>state.upsert);
  return <SkillsPanel
    canManage={me?.permissions.includes("write:skills") ?? false}
    canBind={me?.permissions.includes("write:agents") ?? false}
    onAgentUpdated={upsert}
    onError={handleError}/>;
}

export function ToolsPage() {
  const agents=useWorkspace((state)=>state.agents);
  const me=useAuth((state)=>state.me);
  const handleError=useUi((state)=>state.handle);
  return <ToolsPanel agents={agents} me={me} onError={handleError}/>;
}

export function RunsPage() {
  const agents=useWorkspace((state)=>state.agents);
  const handleError=useUi((state)=>state.handle);
  return <RunsPanel agents={agents} onError={handleError}/>;
}

/** 工作流编排：定义是声明、执行是实例。画布留到有非开发者要用时再做。 */
export function WorkflowsPage() {
  const agents=useWorkspace((state)=>state.agents);
  const handleError=useUi((state)=>state.handle);
  return <WorkflowsPanel agents={agents} onError={handleError}/>;
}

export function CronPage() {
  const agents=useWorkspace((state)=>state.agents);
  const handleError=useUi((state)=>state.handle);
  return <CronPanel agents={agents} onError={handleError}/>;
}

export function ApprovalsPage() {
  const handleError=useUi((state)=>state.handle);
  return <ApprovalPanel onError={handleError}/>;
}

export function UsagePage() {
  const handleError=useUi((state)=>state.handle);
  return <UsagePanel onError={handleError}/>;
}

export function OrgPage() {
  const me=useAuth((state)=>state.me);
  const handleError=useUi((state)=>state.handle);
  const reload=useWorkspace((state)=>state.load);
  return <OrganizationPanel me={me} onError={handleError} onRestored={()=>void reload()}/>;
}

export function SecretsPage() {
  const me=useAuth((state)=>state.me);
  const handleError=useUi((state)=>state.handle);
  return <SecretsPanel
    canManage={me?.permissions.includes("write:secrets") ?? false}
    onError={handleError}/>;
}

export function TeamsPage() {
  const agents=useWorkspace((state)=>state.agents);
  const me=useAuth((state)=>state.me);
  const handleError=useUi((state)=>state.handle);
  return <TeamsPanel agents={agents}
    canManage={me?.permissions.includes("write:agents") ?? false}
    onError={handleError}/>;
}

/** 多渠道网关：配置钉钉 / 企业微信 / 微信公众号，复制回调地址到平台后台。 */
export function ChannelsPage() {
  const agents=useWorkspace((state)=>state.agents);
  const me=useAuth((state)=>state.me);
  const handleError=useUi((state)=>state.handle);
  return <ChannelsPanel agents={agents}
    canManage={me?.permissions.includes("write:agents") ?? false}
    onError={handleError}/>;
}

/** 内容审核：策略与命中事件。编辑需要 write:policy。 */
export function GuardrailsPage() {
  const me=useAuth((state)=>state.me);
  const handleError=useUi((state)=>state.handle);
  return <GuardrailsPanel
    canManage={me?.permissions.includes("write:policy") ?? false}
    onError={handleError}/>;
}
