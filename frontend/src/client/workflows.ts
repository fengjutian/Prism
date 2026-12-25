import type {
  CronJob,
  Page,
  WorkflowDefinition,
  WorkflowExecutionDetail,
  WorkflowSpecValidation,
} from "../types";
import {request} from "./transport";

export type WorkflowTemplate = {
  id: string;
  name: string;
  description: string;
  parameters: string[];
  sample_input?: Record<string, unknown>;
  spec: Record<string, unknown>;
};

export const workflowsApi = {
  workflowTemplates: () => request<{items: WorkflowTemplate[]}>("/workflow-templates"),
  cronJobs: (agentId: string) => request<Page<CronJob>>(`/agents/${agentId}/cron`),
  createCronJob: (agentId: string, data: {name: string; prompt: string; schedule: string}) =>
    request<CronJob>(`/agents/${agentId}/cron`, {method: "POST", body: JSON.stringify(data)}),
  updateCronJob: (id: string, patch: {enabled?: boolean; schedule?: string}) =>
    request<CronJob>(`/cron/${id}`, {method: "PATCH", body: JSON.stringify(patch)}),
  deleteCronJob: (id: string) => request<void>(`/cron/${id}`, {method: "DELETE"}),
  runCronJobNow: (id: string) => request<CronJob>(`/cron/${id}/run-now`, {method: "POST"}),

  /** 工作流定义与执行。定义是声明，执行是实例，两个路径刻意分开。 */
  workflowDefinitions: () => request<Page<WorkflowDefinition>>("/workflow-definitions?limit=100"),
  createWorkflowDefinition: (data: {
    name: string;
    description?: string | null;
    spec: Record<string, unknown>;
    enabled?: boolean;
  }) => request<WorkflowDefinition>("/workflow-definitions", {method: "POST", body: JSON.stringify(data)}),
  updateWorkflowDefinition: (id: string, patch: Record<string, unknown>) =>
    request<WorkflowDefinition>(`/workflow-definitions/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteWorkflowDefinition: (id: string) => request<void>(`/workflow-definitions/${id}`, {method: "DELETE"}),
  validateWorkflowSpec: (spec: Record<string, unknown>) =>
    request<WorkflowSpecValidation>("/workflow-specs/validate", {
      method: "POST",
      body: JSON.stringify({spec}),
    }),
  workflowDiagram: (id: string) => request<{mermaid: string}>(`/workflow-definitions/${id}/diagram`),
  runWorkflow: (id: string, input: Record<string, unknown>) =>
    request<WorkflowExecutionDetail>(`/workflow-definitions/${id}/runs`, {
      method: "POST",
      body: JSON.stringify({input}),
    }),
  workflowExecutions: (workflowId?: string) =>
    request<Page<WorkflowExecutionDetail>>(
      `/workflow-executions?limit=50${workflowId ? `&workflow_id=${encodeURIComponent(workflowId)}` : ""}`,
    ),
  workflowExecution: (id: string) => request<WorkflowExecutionDetail>(`/workflow-executions/${id}`),
  resumeWorkflowExecution: (id: string) =>
    request<WorkflowExecutionDetail>(`/workflow-executions/${id}/resume`, {method: "POST"}),
  approveWorkflowExecution: (id: string, data: {approved: boolean; reason?: string; token?: string}) =>
    request<WorkflowExecutionDetail>(`/workflow-executions/${id}/approve`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  submitWorkflowForm: (id: string, data: {values: Record<string, unknown>; token?: string}) =>
    request<WorkflowExecutionDetail>(`/workflow-executions/${id}/form`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  replayWorkflowNode: (id: string, nodeId: string) =>
    request<WorkflowExecutionDetail>(
      `/workflow-executions/${id}/nodes/${encodeURIComponent(nodeId)}/replay`,
      {method: "POST"},
    ),
};
