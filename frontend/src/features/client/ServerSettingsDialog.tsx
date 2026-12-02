import {useEffect,useState} from "react";
import {CheckCircle2, LoaderCircle, RotateCcw, Server, WifiOff} from "lucide-react";
import {Button, Field, Input, Modal, Typography} from "../../shared/ui/kit";
import {usePreferences} from "../../preferences/Preferences";
import {normalizeApiBase, serverAddress, setApiBase} from "../../client/config";
import {tokenStore} from "../../api";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

type ProbeResult = {ok: boolean; message: string};

/** Change the server the packaged desktop client talks to. */
export function ServerSettingsDialog({open,onOpenChange}:Props) {
  const {t}=usePreferences();
  const [address,setAddress]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [probe,setProbe]=useState<ProbeResult|null>(null);

  useEffect(() => {
    if (!open) return;
    setAddress(serverAddress());
    setBusy(false);
    setError("");
    setProbe(null);
  }, [open]);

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
        const body = res.ok ? (await res.json().catch(() => ({}))) as {version?: string} : {};
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setProbe({
          ok: true,
          message: body.version ? t("连接成功 · 服务端版本 {version}").replace("{version}", body.version) : t("连接成功"),
        });
      } finally {
        window.clearTimeout(timer);
      }
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      setProbe({
        ok: false,
        message: t("无法连接服务端：{message}").replace("{message}", message),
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

  return <Modal
    open={open}
    title={t("服务器连接")}
    onCancel={()=>onOpenChange(false)}
    footer={<>
      <Button onClick={()=>onOpenChange(false)}>{t("取消")}</Button>
      <Button icon={<RotateCcw size={15}/>} loading={busy} onClick={()=>void testConnection()}>
        {t("测试连接")}
      </Button>
      <Button type="primary" disabled={!address.trim()} onClick={save}>{t("保存并重连")}</Button>
    </>}
    width={520}>
    <div className="server-dialog">
      <Typography.Paragraph type="secondary" style={{marginTop:0}}>
        {t("桌面客户端连接到一个 Agent Platform 服务端。支持本地开发地址或企业内网、HTTPS 网关。")}
      </Typography.Paragraph>
      <Field label={t("服务端地址")} error={error || undefined}
        extra={t("可以填写服务根地址，保存时会自动补全 /api/v1。")}>
        <Input value={address} autoFocus prefix={<Server size={16}/>}
          placeholder="http://localhost:8000"
          onChange={(event)=>{ setAddress(event.target.value); setError(""); setProbe(null); }}
          onPressEnter={()=>void testConnection()}/>
      </Field>
      <div className="server-dialog-preview">
        <span>{t("API 基地址")}</span>
        <code>{preview()}</code>
      </div>
      {probe && <div className={`server-probe ${probe.ok ? "is-ok" : "is-error"}`} role="status">
        {busy ? <LoaderCircle size={16} className="ui-spin-icon"/> :
          probe.ok ? <CheckCircle2 size={16}/> : <WifiOff size={16}/>}
        <span>{probe.message}</span>
      </div>}
      <Typography.Paragraph type="secondary" style={{margin:"12px 0 0",fontSize:12}}>
        {t("保存后当前登录会话会退出，客户端将使用新地址重新连接。")}
      </Typography.Paragraph>
    </div>
  </Modal>;
}
