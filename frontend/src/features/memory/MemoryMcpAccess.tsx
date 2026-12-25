import {useCallback, useEffect, useState} from "react";
import {CopyButton, Button, Checkbox, Input, Text, Spin} from "@prism/ui";
import {api} from "../../api";
import type {MemoryToken} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

/** 终端接入：地址 + 配置 + 令牌（只读/读写，可吊销）。 */
export function MemoryMcpAccess() {
  const {t, language} = usePreferences();
  const [tokens, setTokens] = useState<MemoryToken[]>([]);
  const [label, setLabel] = useState("cursor");
  const [readOnly, setReadOnly] = useState(true);
  const [created, setCreated] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [acting, setActing] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const endpoint = `${window.location.origin}/api/v1/mcp/memory`;
  const config = JSON.stringify(
    {
      mcpServers: {memory: {url: endpoint, headers: {Authorization: "Bearer <TOKEN>"}}},
    },
    null,
    2,
  );

  const reload = useCallback(async () => {
    try {
      setTokens(await api.memoryTokens());
    } catch (err) {
      setError(String(err));
    }
  }, []);

  useEffect(() => {
    void reload().finally(() => setLoading(false));
  }, [reload]);

  async function create() {
    if (busy || !label.trim()) return;
    setBusy(true);
    setActing("create");
    try {
      const createdToken = await api.createMemoryToken({label: label.trim(), read_only: readOnly});
      setCreated(createdToken.token);
      await reload();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
      setActing("");
    }
  }

  async function revoke(id: string) {
    if (busy) return;
    setBusy(true);
    setActing(`revoke:${id}`);
    try {
      await api.revokeMemoryToken(id);
      await reload();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
      setActing("");
    }
  }

  return (
    <div className="memory-mcp">
      <p className="muted">{t("支持 Streamable HTTP 的 MCP 客户端可以读写同一份租户级记忆。")}</p>
      <p>
        <Text code>{endpoint}</Text>
      </p>
      <pre className="memory-mcp-config">{config}</pre>
      <CopyButton value={config} label={t("复制配置")} size="small" />

      <h4>{t("终端令牌")}</h4>
      {error && <p role="alert">{error}</p>}
      <div className="memory-actions">
        <Input
          value={label}
          aria-label={t("令牌名称")}
          placeholder={t("令牌名称，例如 cursor")}
          onChange={(event) => setLabel(event.target.value)}
        />
        <Checkbox checked={readOnly} onChange={() => setReadOnly((value) => !value)}>
          {t("只读")}
        </Checkbox>
        <Button
          size="small"
          disabled={busy || !label.trim()}
          loading={acting === "create"}
          onClick={() => void create()}
        >
          {t("创建令牌")}
        </Button>
      </div>
      {created && (
        <div className="memory-token-created">
          <p className="muted">{t("明文只显示这一次，请立即复制。")}</p>
          <Text code>{created}</Text>
          <CopyButton value={created} label={t("复制令牌")} size="small" />
        </div>
      )}
      {loading ? (
        <p role="status" className="muted">
          <Spin size="small" /> {t("加载中…")}
        </p>
      ) : (
        tokens.map((token) => (
          <article key={token.id} className="memory-candidate">
            <div className="memory-candidate-head">
              <strong>
                {token.label} · {token.prefix}…
              </strong>
              <span className="muted">
                {token.read_only ? t("只读") : t("读写")} · {time(token.created_at, language)}
                {token.revoked_at ? ` · ${t("已吊销")}` : ""}
              </span>
            </div>
            {!token.revoked_at && (
              <Button
                size="small"
                danger
                disabled={busy}
                loading={acting === `revoke:${token.id}`}
                onClick={() => void revoke(token.id)}
              >
                {t("吊销")}
              </Button>
            )}
          </article>
        ))
      )}
    </div>
  );
}
