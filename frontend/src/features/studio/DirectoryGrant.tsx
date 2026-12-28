import {Button, Inline} from "@prism/ui";
import {useEffect, useState} from "react";
import {api, request} from "../../api";
import {isTauri} from "../../desktop/runtime";
import {usePreferences} from "../../preferences/Preferences";

type DirectoryState = {path: string; default: boolean; valid: boolean; changed: boolean};

export function DirectoryGrant({
  agentId,
  canManage,
  revision,
  disabled,
  refresh,
}: {
  agentId: string;
  canManage: boolean;
  revision: number;
  disabled: boolean;
  refresh: () => void;
}) {
  const {t} = usePreferences();
  const [status, setStatus] = useState<"checking" | "valid" | "invalid" | "unknown">("checking");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [directory, setDirectory] = useState<DirectoryState | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: Refresh with the tool list, not callback identity.
  useEffect(() => {
    setStatus("checking");
    setDirectory(null);
    const controller = new AbortController();
    request<boolean | DirectoryState>(`/agents/${encodeURIComponent(agentId)}/directory-grant`, {
      signal: controller.signal,
      method: canManage && isTauri() ? "POST" : "GET",
    })
      .then((result) => {
        if (controller.signal.aborted) return;
        if (typeof result === "boolean") {
          setStatus(result ? "valid" : "invalid");
          return;
        }
        setDirectory(result);
        setStatus(result.valid ? "valid" : "invalid");
        if (result.changed) refresh();
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus("unknown");
      });
    return () => controller.abort();
  }, [agentId, revision, canManage]);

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
      <span
        role="status"
        style={{
          color: status === "invalid" ? "var(--danger)" : status === "valid" ? "var(--success)" : undefined,
        }}
      >
        {status === "checking"
          ? t("正在检查目录授权…")
          : status === "valid"
            ? t("授权有效")
            : status === "invalid"
              ? directory?.path && !directory.default
                ? t("自定义目录授权已失效，请重新授权。")
                : t("工作目录未绑定或授权已失效")
              : t("无法确认目录授权，请刷新重试。")}
      </span>
      {directory?.path && (
        <>
          <code style={{overflowWrap: "anywhere"}}>{directory.path}</code>
          <strong>{directory.default ? t("默认目录") : t("自定义目录")}</strong>
        </>
      )}
      {isTauri() ? (
        <Button
          size="small"
          disabled={!canManage || disabled || busy || status === "checking"}
          loading={busy}
          onClick={authorize}
        >
          {status === "valid" ? t("更换目录") : t("重新授权")}
        </Button>
      ) : (
        status === "invalid" && <small>{t("请在桌面端重新授权工作目录。")}</small>
      )}
      {error && <span role="alert">{error}</span>}
    </Inline>
  );
}
