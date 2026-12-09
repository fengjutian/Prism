import {tr} from "../preferences/translator";
import {isTauri} from "./runtime";

const notified = new Set<string>();

export function notifyPendingApproval(payload: unknown): void {
  if (!isTauri() || !payload || typeof payload !== "object") return;
  if (!("approval_id" in payload) || typeof payload.approval_id !== "string" || !payload.approval_id) return;

  const step = "step" in payload && typeof payload.step === "number" ? payload.step : 1;
  const key = `${payload.approval_id}:${step}`;
  if (notified.has(key)) return;
  notified.add(key);

  const question = "tool" in payload && payload.tool === "ask_user_question";
  const title = question ? tr("Prism · Agent 等你回答") : tr("Prism · 工具待审批");
  const body = question ? tr("在 Prism 中回答问题，继续当前任务。") : tr("在 Prism 中查看并处理待审批请求。");
  void import("@tauri-apps/api/core")
    .then(({invoke}) => invoke("show_approval_notification", {title, body}))
    .catch(() => {
      notified.delete(key);
    });
}

export function notifyApprovalResponse<T>(response: T): T {
  if (
    response &&
    typeof response === "object" &&
    "status" in response &&
    response.status === "waiting_approval"
  ) {
    notifyPendingApproval(response);
  }
  return response;
}
