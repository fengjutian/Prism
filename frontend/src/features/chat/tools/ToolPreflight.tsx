import {useEffect, useState} from "react";
import {Link} from "react-router-dom";
import {Button, Drawer} from "@prism/ui";
import {CheckCircle2, ChevronRight, ShieldAlert, Wrench} from "lucide-react";
import {request} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import "./tool-preflight.css";

const visibilityLabels = {
  direct: "直接可用",
  deferred: "需搜索加载",
  absent: "未提供",
  unknown: "无可核对的记录",
};
type Check = {name: string; stage: string; reason: string; visibility?: keyof typeof visibilityLabels};

export function ToolPreflight({
  agentId,
  mode,
  conversationId,
}: {
  agentId: string;
  mode: string;
  conversationId?: string;
}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [checks, setChecks] = useState<Check[]>([]);
  const [status, setStatus] = useState("");
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setChecks([]);
    setStatus("加载中…");
    const query = new URLSearchParams({mode});
    if (conversationId) query.set("conversation_id", conversationId);
    request<{checks: Check[]}>(`/agents/${encodeURIComponent(agentId)}/replication-preflight?${query}`, {
      signal: controller.signal,
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setChecks(data.checks);
          setStatus("");
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus("工具检查失败");
      });
    return () => controller.abort();
  }, [open, agentId, mode, conversationId]);
  const readyCount = checks.filter((row) => row.stage === "ready").length;
  const restrictedCount = checks.length - readyCount;
  return (
    <>
      <Button size="small" icon={<Wrench size={14} aria-hidden="true" />} onClick={() => setOpen(true)}>
        {t("检查工具")}
      </Button>
      <Drawer
        className="tool-preflight-drawer"
        title={t("检查工具")}
        open={open}
        width="min(480px, 100vw)"
        onClose={() => setOpen(false)}
      >
        <div className="tool-preflight-intro">
          <span className="tool-preflight-intro-icon" aria-hidden="true">
            <Wrench size={18} />
          </span>
          <div>
            <strong>{t("工具可用性检查")}</strong>
            <p>{t("查看当前 Agent 在此会话中的工具权限与运行状态。")}</p>
          </div>
        </div>

        {status ? (
          <div className="tool-preflight-loading" role="status">
            <span className="tool-preflight-loading-dot" aria-hidden="true" />
            {t(status)}
          </div>
        ) : (
          <>
            <div className="tool-preflight-summary">
              <span>{t("共 {0} 项工具", checks.length)}</span>
              <span className="tool-preflight-summary-ready">{t("{0} 项可用", readyCount)}</span>
              {restrictedCount > 0 && (
                <span className="tool-preflight-summary-restricted">{t("{0} 项受限", restrictedCount)}</span>
              )}
            </div>

            <ul className="tool-preflight-list">
              {checks.map((row) => {
                const ready = row.stage === "ready";
                return (
                  <li
                    className={`tool-preflight-item ${ready ? "is-ready" : "is-restricted"}`}
                    key={row.name}
                  >
                    <span className="tool-preflight-state-icon" aria-hidden="true">
                      {ready ? <CheckCircle2 size={18} /> : <ShieldAlert size={18} />}
                    </span>
                    <div className="tool-preflight-item-content">
                      <div className="tool-preflight-item-head">
                        <code>{row.name}</code>
                        <span className="tool-preflight-badge">{t(ready ? "可用" : "受限")}</span>
                      </div>
                      {!ready && <p>{t(row.reason)}</p>}
                      {conversationId && (
                        <small>
                          {t("最近运行的模型请求")} · {t(visibilityLabels[row.visibility ?? "unknown"])}
                        </small>
                      )}
                      {row.stage === "policy" && (
                        <Link
                          className="tool-preflight-policy-link"
                          to={`/tools?agent=${encodeURIComponent(agentId)}&tool=${encodeURIComponent(row.name)}`}
                        >
                          {t("查看策略")}
                          <ChevronRight size={14} aria-hidden="true" />
                        </Link>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </Drawer>
    </>
  );
}
