import {useState, type FormEvent} from "react";
import {api, ApiError} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {Alert, Button, FormItem, Input} from "@prism/ui";

export function FirstRunSetup({
  address,
  onCreated,
  onAlreadyInitialized,
}: {
  address: string;
  onCreated: (token: string) => Promise<void>;
  onAlreadyInitialized: () => void;
}) {
  const {t} = usePreferences();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const insecure =
    /^http:\/\//i.test(address) && !/^http:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?=[:/]|$)/i.test(address);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (!username.trim() || Array.from(password).length < 8) {
      setError(t("请输入用户名，并设置至少 8 个字符的密码。"));
      return;
    }
    if (password !== confirmation) {
      setError(t("两次输入的密码不一致。"));
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await api.setupAdmin({username: username.trim(), password});
      await onCreated(result.access_token);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        onAlreadyInitialized();
      } else {
        setError(reason instanceof Error ? reason.message : t("创建管理员失败。"));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)}>
      {insecure && (
        <Alert
          type="warning"
          message={t("当前服务器使用 HTTP。远程部署请先切换到 HTTPS，避免口令在网络中明文传输。")}
        />
      )}
      {error && <Alert type="error" message={error} />}
      <FormItem label={t("管理员用户名")}>
        <Input
          value={username}
          maxLength={200}
          autoComplete="username"
          disabled={busy}
          onChange={(event) => setUsername(event.target.value)}
        />
      </FormItem>
      <FormItem label={t("管理员密码（至少 8 个字符）")}>
        <Input.Password
          value={password}
          maxLength={200}
          autoComplete="new-password"
          disabled={busy}
          onChange={(event) => setPassword(event.target.value)}
        />
      </FormItem>
      <FormItem label={t("确认管理员密码")}>
        <Input.Password
          value={confirmation}
          maxLength={200}
          autoComplete="new-password"
          disabled={busy}
          onChange={(event) => setConfirmation(event.target.value)}
        />
      </FormItem>
      <Button type="primary" htmlType="submit" block loading={busy} style={{marginTop: 18}}>
        {t("创建管理员并进入工作区")}
      </Button>
    </form>
  );
}
