import {useEffect, useState} from "react";
import {Link} from "react-router-dom";
import {Button, Drawer} from "@ui/kit";
import {Wrench} from "lucide-react";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";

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
  return (
    <>
      <Button size="small" icon={<Wrench size={14} aria-hidden="true" />} onClick={() => setOpen(true)}>
        {t("检查工具")}
      </Button>
      <Drawer title={t("检查工具")} open={open} width="min(560px, 100vw)" onClose={() => setOpen(false)}>
        {status && <p role="status">{t(status)}</p>}
        {checks.map((row) => (
          <p key={row.name}>
            <strong>{row.name}</strong> · {t(row.stage === "ready" ? "可用" : row.reason)}
            {row.stage === "policy" && (
              <>
                {" "}
                ·{" "}
                <Link to={`/tools?agent=${encodeURIComponent(agentId)}&tool=${encodeURIComponent(row.name)}`}>
                  {t("查看策略")}
                </Link>
              </>
            )}
            {conversationId && (
              <>
                <br />
                <small>
                  {t("最近运行的模型请求")} · {t(visibilityLabels[row.visibility ?? "unknown"])}
                </small>
              </>
            )}
          </p>
        ))}
      </Drawer>
    </>
  );
}
