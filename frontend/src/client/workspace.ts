import type {Artifact, ArtifactPreview, Page, WorkspaceListing, WorkspaceChanges} from "../types";
import {getApiBase} from "./config";
import {ApiError, authedInit, describeError, request, tokenStore} from "./transport";

export const workspaceApi = {
  artifact: (id: string) => request<Artifact>(`/artifacts/${encodeURIComponent(id)}`),
  /** 产物预览：Word 文档会被服务端转成 Markdown。 */
  artifactLocation: (id: string) => request<string | null>(`/artifacts/${encodeURIComponent(id)}/location`),
  artifactPreview: (id: string) => request<ArtifactPreview>(`/artifacts/${encodeURIComponent(id)}/preview`),
  /**
   * 图片产物的原始字节：接口带 `Content-Disposition: inline`，
   * 界面取回来转 object URL 直接渲染，不用先落盘。
   */
  artifactContent: async (id: string, signal?: AbortSignal) => {
    const res = await fetch(
      `${getApiBase()}/artifacts/${encodeURIComponent(id)}/content`,
      authedInit({signal}, tokenStore.get()),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.blob();
  },
  /** 智能体工作目录（桌面端选中的那个文件夹）的只读浏览：列一层目录。 */
  workspaceListing: (agentId: string, path = "") => {
    const query = path ? `?path=${encodeURIComponent(path)}` : "";
    return request<WorkspaceListing>(`/agents/${encodeURIComponent(agentId)}/workspace${query}`);
  },
  /** 读取工作目录里的一个文件；图片取回来转 object URL，其余格式走下载。 */
  workspaceFile: async (agentId: string, path: string, signal?: AbortSignal) => {
    const query = new URLSearchParams({path});
    const res = await fetch(
      `${getApiBase()}/agents/${encodeURIComponent(agentId)}/workspace/content?${query.toString()}`,
      authedInit({signal}, tokenStore.get()),
    );
    if (!res.ok) throw new ApiError(await describeError(res), res.status);
    return res.blob();
  },
  /** 本次运行期间工作区里新增/修改的文件（只展示，不能作为输入挂载）。 */
  workspaceChanges: (agentId: string, conversationId: string) => {
    const query = new URLSearchParams({conversation_id: conversationId});
    return request<WorkspaceChanges>(
      `/agents/${encodeURIComponent(agentId)}/workspace/changes?${query.toString()}`,
    );
  },
  artifacts: (
    params: {
      run_id?: string;
      conversation_id?: string;
      /** 该 Agent 名下的全部产物（跨会话）。 */
      agent_id?: string;
      tool_name?: string;
      docx_only?: boolean;
      filename?: string;
      limit?: number;
      offset?: number;
    } = {},
  ) => {
    const query = new URLSearchParams();
    if (params.run_id) query.set("run_id", params.run_id);
    if (params.conversation_id) query.set("conversation_id", params.conversation_id);
    if (params.agent_id) query.set("agent_id", params.agent_id);
    if (params.offset) query.set("offset", String(params.offset));
    if (params.tool_name) query.set("tool_name", params.tool_name);
    if (params.docx_only) query.set("docx_only", "true");
    if (params.filename) query.set("filename", params.filename);
    if (params.limit) query.set("limit", String(params.limit));
    const suffix = query.toString();
    return request<Page<Artifact>>(`/artifacts${suffix ? `?${suffix}` : ""}`);
  },
};
