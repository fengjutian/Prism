import type {QuotaStatus, UsageBreakdown, UsageBucket, UsageOverview} from "../types";
import {request} from "./transport";

export const usageApi = {
  usageOverview: (days = 30) => request<UsageOverview>(`/usage/overview?days=${days}`),
  usageTimeline: (days = 30, bucket = "day") =>
    request<UsageBucket[]>(`/usage/timeline?days=${days}&bucket=${bucket}`),
  usageBreakdown: (days = 30, dimension = "agent") =>
    request<UsageBreakdown[]>(`/usage/breakdown?days=${days}&dimension=${dimension}`),
  usageQuota: () => request<QuotaStatus | null>("/usage/quota"),
};
