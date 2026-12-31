import {useEffect, useState} from "react";
import {CheckCircle2, LoaderCircle, RotateCcw, Server, WifiOff} from "lucide-react";
import {Button, FormItem, Input, Modal, Text} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import {normalizeApiBase, serverAddress, setApiBase} from "../../client/config";
import {request, tokenStore} from "../../api";

interface Props {
  firstConnection?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

type ProbeResult = {ok: boolean; message: string};
type BackendStatus = {
  pid: number;
  started_at: string;
  version: string;
  commit: string;
  directory_config: "ready" | "unavailable" | "unconfigured";
};
const directoryLabels = {
  ready: "目录可用",
  unavailable: "已配置，目录不可用",
  unconfigured: "未配置本地目录",
};

/** Change the server the packaged desktop client talks to. */
export function ServerSettingsDialog({open, onOpenChange, firstConnection = false}: Props) {
  const {t} = usePreferences();
  const [address, setAddress] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [backend, setBackend] = useState<BackendStatus | null>(null);
  const [detailsError, setDetailsError] = useState(false);

  useEffect(() => {
    if (!open) return;
    setAddress(firstConnection ? "" : serverAddress());
    setBusy(false);
    setError("");
    setProbe(null);
    setBackend(null);
    setDetailsError(false);
    if (!tokenStore.get()) return;
    const controller = new AbortController();
    request<BackendStatus>("/desktop/backend-status", {signal: controller.signal, cache: "no-store"})
      .then((result) => {
        if (!controller.signal.aborted) setBackend(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) setDetailsError(true);
      });
    return () => controller.abort();
  }, [open, firstConnection]);

  function preview(): string {
    if (!address.trim()) return t("请输入服务器地址");
    try {
      return normalizeApiBase(address);
    } catch (reason) {
      return reason instanceof Error ? reason.message : String(reason);
    }
  }

  async function testConnection() {
    setBusy(true);
    setError("");
    setProbe(null);
    try {
      const base = normalizeApiBase(address);
      const origin = new URL(base).origin;
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 6000);
      try {
        const res = await fetch(`${origin}/health`, {
          cache: "no-store",
          signal: controller.signal,
        });
        const body = res.ok ? ((await res.json().catch(() => ({}))) as {version?: string}) : {};
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        // /health 只证明进程活着：真正的接口还要过预检与来源白名单。
        // 再打一个免登录接口，拿到任何 HTTP 响应都算通（401 只是没带凭据），
        // 只有「浏览器拿不到响应」才是 CORS / 网关把请求挡了——
        // 这正是「状态显示已连接、一操作就报连不上」的来源。
        let apiReachable = true;
        try {
          await fetch(`${base}/me`, {cache: "no-store", signal: controller.signal});
        } catch (reason) {
          if (reason instanceof Error && reason.name === "AbortError") throw reason;
          apiReachable = false;
        }
        setProbe(
          apiReachable
            ? {
                ok: true,
                message: body.version ? t("连接成功 · 服务端版本 {0}", body.version) : t("连接成功"),
              }
            : {
                ok: false,
                message: t(
                  "服务端可达，但接口请求被拦截（{0}）：请把它加入后端 CORS_ORIGINS，并让代理放行 OPTIONS 预检。",
                  window.location.origin,
                ),
              },
        );
      } finally {
        window.clearTimeout(timer);
      }
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      setProbe({
        ok: false,
        message: t("无法连接服务端：{0}", message),
      });
    } finally {
      setBusy(false);
    }
  }

  function save() {
    try {
      setApiBase(address);
      tokenStore.set("");
      onOpenChange(false);
      window.location.reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return (
    <Modal
      open={open}
      title={t("服务器连接")}
      onCancel={() => onOpenChange(false)}
      footer={
        <>
          <Button onClick={() => onOpenChange(false)}>{t("取消")}</Button>
          <Button icon={<RotateCcw size={15} />} loading={busy} onClick={() => void testConnection()}>
            {t("测试连接")}
          </Button>
          <Button type="primary" disabled={!address.trim()} onClick={save}>
            {t("保存并重连")}
          </Button>
        </>
      }
      width={520}
    >
      <div className="server-dialog">
        {backend && (
          <div className="server-dialog-preview server-process-details">
            <strong>
              {t("当前后端")} · {serverAddress()}
            </strong>
            <div>
              PID {backend.pid} · {t("启动时间")} {new Date(backend.started_at).toLocaleString()}
            </div>
            <div>
              {backend.version} · <code>{backend.commit}</code>
            </div>
            <div>{t(directoryLabels[backend.directory_config])}</div>
          </div>
        )}
        {detailsError && (
          <Text as="p" type="secondary">
            {t("当前后端未返回进程详情")}
          </Text>
        )}
        <Text as="p" type="secondary" style={{marginTop: 0}}>
          {t("桌面客户端连接到一个 Prism 服务端。支持本地开发地址或企业内网、HTTPS 网关。")}
        </Text>
        <FormItem
          label={t("服务端地址")}
          error={error || undefined}
          extra={t("可以填写服务根地址，保存时会自动补全 /api/v1。")}
        >
          <Input
            value={address}
            autoFocus
            prefix={<Server size={16} />}
            placeholder="http://localhost:8000"
            onChange={(event) => {
              setAddress(event.target.value);
              setError("");
              setProbe(null);
            }}
            onPressEnter={() => void testConnection()}
          />
        </FormItem>
        <div className="server-dialog-preview">
          <span>{t("API 基地址")}</span>
          <code>{preview()}</code>
        </div>
        {probe && (
          <div className={`server-probe ${probe.ok ? "is-ok" : "is-error"}`} role="status">
            {busy ? (
              <LoaderCircle size={16} className="ui-spin-icon" />
            ) : probe.ok ? (
              <CheckCircle2 size={16} />
            ) : (
              <WifiOff size={16} />
            )}
            <span>{probe.message}</span>
          </div>
        )}
        <Text as="p" type="secondary" style={{margin: "12px 0 0", fontSize: 12}}>
          {t("保存后当前登录会话会退出，客户端将使用新地址重新连接。")}
        </Text>
      </div>
    </Modal>
  );
}
