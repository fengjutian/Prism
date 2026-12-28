import {Button, Inline} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../api";
import {isTauri} from "../../desktop/runtime";
import {usePreferences} from "../../preferences/Preferences";

export function DirectoryGrant({
  agentId,
  revision,
  disabled,
  refresh,
}: {
  agentId: string;
  revision: number;
  disabled: boolean;
  refresh: () => void;
}) {
  const {t} = usePreferences();
  const [status, setStatus] = useState<"checking" | "valid" | "invalid" | "unknown">("checking");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // biome-ignore lint/correctness/useExhaustiveDependencies: Refresh the grant together with the tool list.
  useEffect(() => {
    setStatus("checking");
    const controller = new AbortController();
    request<boolean>(`/agents/${encodeURIComponent(agentId)}/directory-grant`, {signal: controller.signal})
      .then((valid) => {
        if (!controller.signal.aborted) setStatus(valid ? "valid" : "invalid");
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus("unknown");
      });
    return () => controller.abort();
  }, [agentId, revision]);

  async function authorize() {
    setBusy(true);
    setError("");
    try {
      const {invoke} = await import("@tauri-apps/api/core");
      const path = await invoke<string | null>("choose_agent_work_directory", {agentId});
      if (!path) return;
      try {
        await api.updateAgent(agentId, {refresh_local_directory_grant: true});
      } finally {
        refresh();
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Inline wrap>
      <span role="status" style={{color: status === "invalid" ? "var(--danger)" : undefined}}>
        {status === "checking"
          ? t("正在检查目录授权…")
          : status === "valid"
            ? t("工作目录授权有效")
            : status === "invalid"
              ? t("工作目录未绑定或授权已失效")
              : t("无法确认目录授权，请刷新重试。")}
      </span>
      {isTauri() ? (
        <Button
          size="small"
          disabled={disabled || busy || status === "checking"}
          loading={busy}
          onClick={authorize}
        >
          {t("重新授权")}
        </Button>
      ) : (
        status === "invalid" && <small>{t("请在桌面端重新授权工作目录。")}</small>
      )}
      {error && <span role="alert">{error}</span>}
    </Inline>
  );
}
