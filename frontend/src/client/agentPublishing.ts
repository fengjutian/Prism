import type {AgentRelease, AgentRestoreResult, AgentVersion, AgentVersionDetail} from "../types";
import {request} from "./transport";

export const agentPublishingApi = {
  agentVersions: (id: string) => request<AgentVersion[]>(`/agents/${encodeURIComponent(id)}/versions`),
  createAgentVersion: (id: string, label: string | null) =>
    request<AgentVersionDetail>(`/agents/${encodeURIComponent(id)}/versions`, {
      method: "POST",
      body: JSON.stringify({label}),
    }),
  restoreAgentVersion: (id: string, versionId: string) =>
    request<AgentRestoreResult>(
      `/agents/${encodeURIComponent(id)}/versions/${encodeURIComponent(versionId)}/restore`,
      {
        method: "POST",
      },
    ),
  agentReleases: (id: string, includeArchived = false) =>
    request<AgentRelease[]>(`/agents/${encodeURIComponent(id)}/releases?include_archived=${includeArchived}`),
  publishAgentRelease: (
    id: string,
    data: {version_id: string; channel: "stable" | "canary"; traffic_percent?: number; label?: string | null},
  ) =>
    request<AgentRelease>(`/agents/${encodeURIComponent(id)}/releases`, {
      method: "POST",
      body: JSON.stringify({traffic_percent: 0, ...data}),
    }),
  updateAgentReleaseTraffic: (id: string, releaseId: string, trafficPercent: number) =>
    request<AgentRelease>(`/agents/${encodeURIComponent(id)}/releases/${encodeURIComponent(releaseId)}`, {
      method: "PATCH",
      body: JSON.stringify({traffic_percent: trafficPercent}),
    }),
  promoteAgentRelease: (id: string, releaseId: string) =>
    request<AgentRelease>(
      `/agents/${encodeURIComponent(id)}/releases/${encodeURIComponent(releaseId)}/promote`,
      {
        method: "POST",
      },
    ),
  archiveAgentRelease: (id: string, releaseId: string) =>
    request<void>(`/agents/${encodeURIComponent(id)}/releases/${encodeURIComponent(releaseId)}`, {
      method: "DELETE",
    }),
};
