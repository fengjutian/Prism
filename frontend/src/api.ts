import type {Agent,AgentTool,AgentRestoreResult,AgentVersion,AgentVersionDetail,Approval,Artifact,AuditLog,AuditVerify,Conversation,CronJob,KnowledgeBase,KnowledgeDocument,KnowledgeSearchResponse,Me,Membership,Memory,Message,MessageAttachment,Page,Plugin,PolicyRule,Run,RunEvent,SearchHit,SearchResponse,SendMessageResponse,Skill,SkillReferences,SlashCommand,SlashCommandList,SlashExecuteResult,Tenant,Tool,UsageBreakdown,UsageBucket,UsageOverview} from "./types";

const BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";
const KEY_STORAGE = "agentPlatformApiKey";

/** 带 HTTP 状态码的错误，便于区分 401（需要重新输入密钥）与其他失败。 */
export class ApiError extends Error {
 readonly status:number;
 constructor(message:string,status:number){
  super(message);
  this.name="ApiError";
  this.status=status;
 }
}

/**
 * API Key 只保存在浏览器本地，不进构建产物。
 * 生产环境若要更强的方案，应改成后端签发的短期会话令牌。
 */
export const keyStore={
 get():string{return localStorage.getItem(KEY_STORAGE) ?? "";},
 set(value:string):void{
  const trimmed=value.trim();
  if(trimmed) localStorage.setItem(KEY_STORAGE,trimmed); else localStorage.removeItem(KEY_STORAGE);
 },
};

/** 把后端的统一错误信封翻译成可展示的文案，附上 request_id 便于排查。 */
async function describeError(res:Response):Promise<string>{
 const text = await res.text();
 try{
  const body = JSON.parse(text);
  const err = body?.error;
  if(err?.message) return err.request_id ? `${err.message}（${err.request_id}）` : err.message;
 }catch{ /* 非 JSON，回退到原文 */ }
 return text || `HTTP ${res.status}`;
}

async function request<T>(path:string, init?:RequestInit):Promise<T>{
 const key = keyStore.get();
 const res = await fetch(`${BASE}${path}`,{
  ...init,
  headers:{
   "Content-Type":"application/json",
   ...(key ? {Authorization:`Bearer ${key}`} : {}),
   ...init?.headers,
  },
 });
 if(!res.ok) throw new ApiError(await describeError(res), res.status);
 if(res.status===204) return undefined as T;
 return res.json() as Promise<T>;
}

export const api={
 agents:()=>request<Page<Agent>>("/agents"), createAgent:(data:Pick<Agent,"name"|"description"|"system_prompt"|"model">)=>request<Agent>("/agents",{method:"POST",body:JSON.stringify(data)}),
 /** 改 Agent 配置。服务端会在保存之后自动存一版。 */
 updateAgent:(id:string,patch:Partial<Pick<Agent,"name"|"description"|"system_prompt"|"model"|"skill_names">>)=>
  request<Agent>(`/agents/${id}`,{method:"PATCH",body:JSON.stringify(patch)}),
 /** 版本列表（不含快照全文）。 */
 agentVersions:(id:string)=>request<AgentVersion[]>(`/agents/${id}/versions`),
 /** 版本详情（含快照全文）。 */
 agentVersion:(id:string,versionId:string)=>
  request<AgentVersionDetail>(`/agents/${id}/versions/${encodeURIComponent(versionId)}`),
 /** 手动存一版，可带标签。 */
 createAgentVersion:(id:string,label?:string)=>
  request<AgentVersion>(`/agents/${id}/versions`,{method:"POST",body:JSON.stringify(label?{label}:{})}),
 /** 回滚到某一版。服务端只改快照里有的字段。 */
 restoreAgentVersion:(id:string,versionId:string)=>
  request<AgentRestoreResult>(`/agents/${id}/versions/${encodeURIComponent(versionId)}/restore`,{method:"POST"}),
 conversations:(id:string)=>request<Page<Conversation>>(`/agents/${id}/conversations`),
 conversation:(id:string)=>request<Conversation>(`/conversations/${id}`),
 createConversation:(id:string)=>request<Conversation>(`/agents/${id}/conversations`,{method:"POST",body:JSON.stringify({title:"New conversation"})}),
 messages:(id:string)=>request<Page<Message>>(`/conversations/${id}/messages`),
 attachments:(id:string)=>request<Page<MessageAttachment>>(`/conversations/${id}/attachments`),
 /** 删掉一个还没被消息引用的附件（已被引用的服务端返回 409）。 */
 deleteAttachment:(conversationId:string,attachmentId:string)=>
  request<void>(`/conversations/${conversationId}/attachments/${encodeURIComponent(attachmentId)}`,{method:"DELETE"}),
 /** 上传聊天附件：multipart，服务端解析成纯文本后登记，返回附件 id 供发消息时引用。 */
 uploadAttachment:async (conversationId:string,file:File)=>{
  const key = keyStore.get();
  const body = new FormData();
  body.append("file", file);
  const res = await fetch(`${BASE}/conversations/${conversationId}/attachments`,{
   method:"POST",
   headers:key ? {Authorization:`Bearer ${key}`} : {},
   body,
  });
  if(!res.ok) throw new ApiError(await describeError(res), res.status);
  return res.json() as Promise<MessageAttachment>;
 },
 forkConversation:(id:string, upToMessageId?:string)=>
  request<{conversation:Conversation;messages:number}>(`/conversations/${id}/fork`,{
   method:"POST", body:JSON.stringify(upToMessageId ? {up_to_message_id:upToMessageId} : {}),
  }),
 updateConversation:(id:string, patch:{title?:string;mode?:string})=>
  request<Conversation>(`/conversations/${id}`,{method:"PATCH",body:JSON.stringify(patch)}),
 sendMessage:(id:string,content:string)=>request<SendMessageResponse>(`/conversations/${id}/messages`,{method:"POST",body:JSON.stringify({content})}),

 me:()=>request<Me>("/me"),

 /** 全局搜索：跨会话、消息、Agent、工具、知识库。 */
 search:(q:string,scope="all",limit=20)=>{
  const query=new URLSearchParams({q,scope,limit:String(limit)});
  return request<SearchResponse>(`/search?${query.toString()}`);
 },

 tools:()=>request<Page<Tool>>("/tools"),
 createTool:(data:{name:string;description?:string;input_schema?:Record<string,unknown>;execution_type?:"builtin"|"mcp"|"executor";config?:Record<string,unknown>})=>
  request<Tool>("/tools",{method:"POST",body:JSON.stringify(data)}),
 updateTool:(id:string,patch:{enabled?:boolean;description?:string})=>
  request<Tool>(`/tools/${id}`,{method:"PATCH",body:JSON.stringify(patch)}),
 agentTools:(agentId:string)=>request<Page<AgentTool>>(`/agents/${agentId}/tools`),

 /**
  * 技能列表。默认拉满一页（服务端上限 200），因为 Agent 的技能选择器
  * 需要一次看到全部候选，不能只给前 50 条让人猜还有没有。
  */
 skills:(limit=200)=>request<Page<Skill>>(`/skills?limit=${limit}`),
 createSkill:(data:{name:string;description?:string;instructions:string;enabled?:boolean})=>
  request<Skill>("/skills",{method:"POST",body:JSON.stringify(data)}),
 updateSkill:(id:string,patch:{description?:string;instructions?:string;enabled?:boolean})=>
  request<Skill>(`/skills/${encodeURIComponent(id)}`,{method:"PATCH",body:JSON.stringify(patch)}),
 /** 删除技能。被人引用的技能服务端会拒（409），details 列出引用的 Agent。 */
 deleteSkill:(id:string)=>
  request<void>(`/skills/${encodeURIComponent(id)}`,{method:"DELETE"}),
 /** 谁在引用这个技能——删除之前先看这个，才知道该先去哪儿摘引用。 */
 skillReferences:(id:string)=>
  request<SkillReferences>(`/skills/${encodeURIComponent(id)}/references`),

 /** 斜杠命令目录。服务端是唯一真相源，前端菜单与 /help 都读它。 */
 slashCommands:()=>request<SlashCommandList>("/slash/commands"),
 /** 执行一条服务端斜杠命令（只读，不调模型）。 */
 slashExecute:(command:string,conversationId?:string,args="")=>
  request<SlashExecuteResult>("/slash/execute",{
   method:"POST",
   body:JSON.stringify({command,args,conversation_id:conversationId??null}),
  }),

 plugins:()=>request<Plugin[]>("/tools/plugins"),
 registerPlugin:(name:string)=>
  request<Tool>(`/tools/plugins/${encodeURIComponent(name)}/register`,{method:"POST"}),

 policyRules:(agentId:string)=>request<Page<PolicyRule>>(`/policy-rules?agent_id=${encodeURIComponent(agentId)}`),
 createPolicyRule:(data:{agent_id:string|null;tool_name:string;effect:"allow"|"deny";priority?:number})=>
  request<PolicyRule>("/policy-rules",{method:"POST",body:JSON.stringify(data)}),

 auditLogs:(limit=20)=>request<Page<AuditLog>>(`/audit-logs?limit=${limit}`),
 /**
  * 审计事件筛选。
  * action / resource / actor 都是**前缀匹配**（run_id 是精确匹配），
  * 通配符会被服务端转义——搜 `%` 不会变成"匹配所有"。
  */
 auditQuery:(params:{action?:string;resource?:string;actor?:string;run_id?:string;limit?:number;offset?:number}={})=>{
  const query=new URLSearchParams();
  for(const [key,value] of Object.entries(params)){
   if(value!==undefined&&value!=="") query.set(key,String(value));
  }
  return request<Page<AuditLog>>(`/audit-logs?${query.toString()}`);
 },
 /** 本租户已出现过的审计动作清单（服务端按实际数据生成，不硬编码）。 */
 auditActions:()=>request<string[]>("/audit-logs/actions"),
 /** 校验审计哈希链：记录有没有被改过或删过。 */
 auditVerify:()=>request<AuditVerify>("/audit-logs/verify"),

 runs:(agentId?:string,limit=20)=>
  request<Page<Run>>(`/runs?limit=${limit}${agentId?`&agent_id=${encodeURIComponent(agentId)}`:""}`),
 runEvents:(runId:string)=>request<Page<RunEvent>>(`/runs/${runId}/events?limit=100`),

 currentTenant:()=>request<Tenant>("/tenants/current"), createTenant:(data:{id:string;name:string})=>
  request<Tenant>("/tenants",{method:"POST",body:JSON.stringify(data)}),
 memberships:(limit=100)=>request<Page<Membership>>(`/memberships?limit=${limit}`),
 addMembership:(data:{subject:string;role:string})=>
  request<Membership>("/memberships",{method:"POST",body:JSON.stringify(data)}),
 updateMembership:(id:string,role:string)=>
  request<Membership>(`/memberships/${id}`,{method:"PATCH",body:JSON.stringify({role})}),
 removeMembership:(id:string)=>request<void>(`/memberships/${id}`,{method:"DELETE"}),

 /** 导入备份：merge 语义，服务端返回新建与跳过的条数。 */
 importBackup:(payload:unknown)=>
  request<{created:Record<string,number>;skipped:Record<string,number>}>("/backup/import",{
   method:"POST", body:JSON.stringify(payload),
  }),

 memories:(q?:string)=>request<Page<Memory>>(`/memories${q?`?q=${encodeURIComponent(q)}`:""}`),
 createMemory:(data:{content:string;tags?:string[];agent_id?:string})=>
  request<Memory>("/memories",{method:"POST",body:JSON.stringify(data)}),
 deleteMemory:(id:string)=>request<void>(`/memories/${id}`,{method:"DELETE"}),

 approvals:(status="pending")=>request<Page<Approval>>(`/approvals?status=${status}`),
 approve:(id:string,reason?:string)=>request<SendMessageResponse | {status:string}>(`/approvals/${id}/approve`,{method:"POST",body:JSON.stringify({reason})}),
 reject:(id:string,reason?:string)=>request<SendMessageResponse | {status:string}>(`/approvals/${id}/reject`,{method:"POST",body:JSON.stringify({reason})}),

 cronJobs:(agentId:string)=>request<Page<CronJob>>(`/agents/${agentId}/cron`),
 createCronJob:(agentId:string,data:{name:string;prompt:string;schedule:string})=>
  request<CronJob>(`/agents/${agentId}/cron`,{method:"POST",body:JSON.stringify(data)}),
 updateCronJob:(id:string,patch:{enabled?:boolean;schedule?:string})=>
  request<CronJob>(`/cron/${id}`,{method:"PATCH",body:JSON.stringify(patch)}),
 deleteCronJob:(id:string)=>request<void>(`/cron/${id}`,{method:"DELETE"}),
 runCronJobNow:(id:string)=>request<CronJob>(`/cron/${id}/run-now`,{method:"POST"}),

 knowledgeBases:()=>request<Page<KnowledgeBase>>("/knowledge-bases"),
 createKnowledgeBase:(data:{name:string;description?:string})=>
  request<KnowledgeBase>("/knowledge-bases",{method:"POST",body:JSON.stringify(data)}),
 deleteKnowledgeBase:(id:string)=>request<void>(`/knowledge-bases/${id}`,{method:"DELETE"}),
 knowledgeDocuments:(baseId:string)=>request<Page<KnowledgeDocument>>(`/knowledge-bases/${baseId}/documents`),
 uploadKnowledgeDocument:async (baseId:string,file:File)=>{
  const key = keyStore.get();
  const body = new FormData();
  body.append("file", file);
  const res = await fetch(`${BASE}/knowledge-bases/${baseId}/documents/upload`,{
   method:"POST",
   headers:key ? {Authorization:`Bearer ${key}`} : {},
   body,
  });
  if(!res.ok) throw new ApiError(await describeError(res), res.status);
  return res.json() as Promise<KnowledgeDocument>;
 },

 addKnowledgeDocument:(baseId:string,data:{name:string;content:string})=>
  request<KnowledgeDocument>(`/knowledge-bases/${baseId}/documents`,{method:"POST",body:JSON.stringify(data)}),
 deleteKnowledgeDocument:(baseId:string,id:string)=>
  request<void>(`/knowledge-bases/${baseId}/documents/${id}`,{method:"DELETE"}),
 searchKnowledge:(baseId:string,query:string,limit=4)=>
  request<KnowledgeSearchResponse>(`/knowledge-bases/${baseId}/search`,{method:"POST",body:JSON.stringify({query,limit})}),

 usageOverview:(days=30)=>request<UsageOverview>(`/usage/overview?days=${days}`),
 usageTimeline:(days=30,bucket="day")=>request<UsageBucket[]>(`/usage/timeline?days=${days}&bucket=${bucket}`),
 usageBreakdown:(days=30,dimension="agent")=>request<UsageBreakdown[]>(`/usage/breakdown?days=${days}&dimension=${dimension}`),

 artifacts:(params:{run_id?:string;tool_name?:string;limit?:number}={})=>{
  const query=new URLSearchParams();
  if(params.run_id) query.set("run_id",params.run_id);
  if(params.tool_name) query.set("tool_name",params.tool_name);
  if(params.limit) query.set("limit",String(params.limit));
  const suffix=query.toString();
  return request<Page<Artifact>>(`/artifacts${suffix?`?${suffix}`:""}`);
 },
};

/**
 * 下载产物文件。
 * 下载接口要带 Authorization 头，所以不能用普通 <a href>——得自己取 blob 再触发保存。
 */
export async function downloadArtifact(id:string, filename:string):Promise<void>{
 const key=keyStore.get();
 const res=await fetch(`${BASE}/artifacts/${encodeURIComponent(id)}/download`,{
  headers:{...(key?{Authorization:`Bearer ${key}`}:{})},
 });
 if(!res.ok) throw new ApiError(await describeError(res), res.status);
 const blob=await res.blob();
 const url=URL.createObjectURL(blob);
 const link=document.createElement("a");
 link.href=url;
 link.download=filename;
 document.body.appendChild(link);
 link.click();
 link.remove();
 // 立刻 revoke 会让部分浏览器来不及开始下载，延后一点再回收
 setTimeout(()=>URL.revokeObjectURL(url),1000);
}

/** 导出本租户备份：服务端返回附件，这里取 blob 落盘。 */
export async function downloadBackup():Promise<void>{
 const key=keyStore.get();
 const res=await fetch(`${BASE}/backup/export`,{
  headers:{...(key?{Authorization:`Bearer ${key}`}:{})},
 });
 if(!res.ok) throw new ApiError(await describeError(res), res.status);
 const blob=await res.blob();
 const url=URL.createObjectURL(blob);
 const link=document.createElement("a");
 link.href=url;
 // 文件名交给服务端在 Content-Disposition 里给，这里给个兜底名
 link.download="backup.json";
 document.body.appendChild(link);
 link.click();
 link.remove();
 setTimeout(()=>URL.revokeObjectURL(url),1000);
}

/**
 * 导出用量报表成 xlsx。
 * 服务端返回附件，文件名在 Content-Disposition 里；这里给个兜底名。
 */
export async function downloadUsageXlsx(days:number):Promise<void>{
 const key=keyStore.get();
 const res=await fetch(`${BASE}/usage/export.xlsx?days=${days}`,{
  headers:{...(key?{Authorization:`Bearer ${key}`}:{})},
 });
 if(!res.ok) throw new ApiError(await describeError(res), res.status);
 const blob=await res.blob();
 const url=URL.createObjectURL(blob);
 const link=document.createElement("a");
 link.href=url;
 link.download=`usage-${days}d.xlsx`;
 document.body.appendChild(link);
 link.click();
 link.remove();
 setTimeout(()=>URL.revokeObjectURL(url),1000);
}

/** 流式回调：服务端按 SSE 事件推送。 */
export interface StreamHandlers {
 onStarted?(runId:string):void;
 onDelta?(text:string):void;
 onToolCall?(tool:string):void;
 onToolResult?(tool:string,status:string):void;
 /** 执行器日志行：容器还在跑的时候就到了。 */
 onToolLog?(tool:string,stream:string,text:string):void;
 onCompleted?(payload:{run_id:string;user_message:Message;assistant_message:Message}):void;
 onEnd?(status:string,reason?:string):void;
 onApprovalRequired?(approvalId:string,tool:string):void;
 onError?(code:string,message:string):void;
}

function handleSseChunk(chunk:string,handlers:StreamHandlers){
 let event="message";
 let data="";
 for(const line of chunk.split("\n")){
  if(line.startsWith("event:")) event=line.slice(6).trim();
  else if(line.startsWith("data:")) data+=line.slice(5).trim();
 }
 if(!data) return;

 let payload:Record<string,unknown>;
 try{payload=JSON.parse(data) as Record<string,unknown>;}catch{return;}

 if(event==="run.started") handlers.onStarted?.(String(payload.run_id ?? ""));
 else if(event==="delta") handlers.onDelta?.(String(payload.text ?? ""));
 else if(event==="tool.call") handlers.onToolCall?.(String(payload.tool ?? ""));
 else if(event==="tool.result") handlers.onToolResult?.(String(payload.tool ?? ""),String(payload.status ?? ""));
 else if(event==="tool.log") handlers.onToolLog?.(String(payload.tool ?? ""),String(payload.stream ?? "stderr"),String(payload.text ?? ""));
 else if(event==="completed") handlers.onCompleted?.(payload as never);
 else if(event==="stream.end") handlers.onEnd?.(String(payload.status ?? ""),payload.reason ? String(payload.reason) : undefined);
 else if(event==="run.waiting_approval") handlers.onApprovalRequired?.(String(payload.approval_id ?? ""),String(payload.tool ?? ""));
 else if(event==="error") handlers.onError?.(String(payload.code ?? "error"),String(payload.message ?? ""));
}

async function consumeSse(body:ReadableStream<Uint8Array>,handlers:StreamHandlers):Promise<void>{
 const reader = body.getReader();
 const decoder = new TextDecoder();
 let buffer = "";
 while(true){
  const {done,value} = await reader.read();
  if(done) break;
  buffer += decoder.decode(value,{stream:true});
  let boundary = buffer.indexOf("\n\n");
  while(boundary >= 0){
   handleSseChunk(buffer.slice(0,boundary),handlers);
   buffer = buffer.slice(boundary+2);
   boundary = buffer.indexOf("\n\n");
  }
 }
 if(buffer.trim()) handleSseChunk(buffer,handlers);
}

/**
 * 以 SSE 流式发送消息。
 * 注意：这里不能用 EventSource（它只支持 GET 且不能带 Authorization 头），
 * 因此用 fetch + ReadableStream 自己解析。
 */
export async function sendMessageStream(conversationId:string,content:string,handlers:StreamHandlers,attachmentIds?:string[]):Promise<void>{
 const key = keyStore.get();
 const res = await fetch(`${BASE}/conversations/${conversationId}/messages/stream`,{
  method:"POST",
  headers:{"Content-Type":"application/json",...(key ? {Authorization:`Bearer ${key}`} : {})},
  body:JSON.stringify({content,...(attachmentIds?.length ? {attachment_ids:attachmentIds} : {})}),
 });
 if(!res.ok) throw new ApiError(await describeError(res), res.status);
 if(!res.body) throw new ApiError("当前环境不支持流式响应",0);
 await consumeSse(res.body,handlers);
}

/**
 * 断线续传：按游标回放某次运行的事件。
 * 服务端会一直跟随到运行结束（或超时），因此这里可能等待较久。
 */
export async function resumeRunStream(runId:string,handlers:StreamHandlers,after=0):Promise<void>{
 const key = keyStore.get();
 const res = await fetch(`${BASE}/runs/${runId}/events/stream?after=${after}`,{
  headers:{...(key ? {Authorization:`Bearer ${key}`} : {})},
 });
 if(!res.ok) throw new ApiError(await describeError(res), res.status);
 if(!res.body) throw new ApiError("当前环境不支持流式响应",0);
 await consumeSse(res.body,handlers);
}
