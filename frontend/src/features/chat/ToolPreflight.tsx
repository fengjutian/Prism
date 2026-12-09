import {useEffect, useState} from "react";
import {Link} from "react-router-dom";
import {Button, Modal} from "@ui/kit";
import {request} from "../../api";
import {usePreferences} from "../../preferences/Preferences";

type Check = {name: string; stage: string; reason: string};

export function ToolPreflight({agentId, mode}: {agentId: string; mode: string}) {
  const {t} = usePreferences();
  const [open, setOpen] = useState(false);
  const [checks, setChecks] = useState<Check[]>([]);
  const [status, setStatus] = useState("");
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setChecks([]);
    setStatus("加载中…");
    request<{checks: Check[]}>(`/agents/${encodeURIComponent(agentId)}/replication-preflight?mode=${mode}`, {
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
  }, [open, agentId, mode]);
  return (
    <>
      <Button size="small" onClick={() => setOpen(true)}>
        {t("检查工具")}
      </Button>
      <Modal title={t("检查工具")} open={open} onCancel={() => setOpen(false)} footer={null}>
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
          </p>
        ))}
      </Modal>
    </>
  );
}
