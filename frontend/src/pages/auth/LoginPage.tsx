import {useEffect, useState} from "react";

import type {FormEvent} from "react";
import {Navigate, useNavigate} from "react-router-dom";
import {LogIn} from "lucide-react";
import {Alert, Button, Card, Field, Input, Typography} from "../../shared/ui/kit";
import {PreferenceControls} from "../../preferences/PreferenceControls";
import {usePreferences} from "../../preferences/Preferences";
import {getOidcConfig, startOidcLogin} from "../../auth/oidc";
import {api} from "../../api";
import {useAuth} from "../../stores/auth";

export function LoginPage() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const token = useAuth((state) => state.token);
  const rejected = useAuth((state) => state.rejected);
  const signInWithToken = useAuth((state) => state.signInWithToken);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [ssoBusy, setSsoBusy] = useState(false);
  const [ldapBusy, setLdapBusy] = useState(false);
  const [oauthBusy, setOauthBusy] = useState(false);
  const [methods, setMethods] = useState<{oauth: boolean; ldap: boolean} | null>(null);
  const [error, setError] = useState("");
  const oidcConfigured = getOidcConfig() !== null;

  useEffect(() => {
    let alive = true;
    void api
      .authMethods()
      .then((value) => {
        if (alive) setMethods(value);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  if (token) return <Navigate to="/chat" replace />;

  async function loginWithPassword(event: FormEvent) {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError(t("请输入用户名和密码"));
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await api.passwordLogin({username: username.trim(), password});
      const ok = await signInWithToken(result.access_token);
      if (ok)
        navigate(sessionStorage.getItem("agent-platform.pendingInvite") ? "/invite" : "/chat", {
          replace: true,
        });
      else setError(t("用户名或密码不正确"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function loginWithLdap() {
    if (!username.trim() || !password) {
      setError(t("请输入用户名和密码"));
      return;
    }
    setLdapBusy(true);
    setError("");
    try {
      const result = await api.ldapLogin({username: username.trim(), password});
      const ok = await signInWithToken(result.access_token);
      if (ok)
        navigate(sessionStorage.getItem("agent-platform.pendingInvite") ? "/invite" : "/chat", {
          replace: true,
        });
      else setError(t("LDAP 目录拒绝了这次登录。"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLdapBusy(false);
    }
  }

  async function loginWithOauth() {
    setOauthBusy(true);
    setError("");
    try {
      const {authorize_url} = await api.startOAuth("/chat");
      window.location.assign(authorize_url);
    } catch (reason) {
      setOauthBusy(false);
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }
  async function loginWithOidc() {
    setSsoBusy(true);
    setError("");
    try {
      await startOidcLogin("/chat");
    } catch (reason) {
      setSsoBusy(false);
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return (
    <div className="shell">
      <div className="auth-preferences">
        <PreferenceControls />
      </div>
      <main>
        <section className="chat">
          <div className="welcome">
            <Card style={{width: "min(440px,calc(100vw - 40px))", textAlign: "left"}}>
              <Typography.Title level={3} style={{marginTop: 0}}>
                {t("登录 Prism")}
              </Typography.Title>
              <Typography.Paragraph type="secondary">
                {t("使用账号密码登录，或使用企业统一身份（OIDC）。")}
              </Typography.Paragraph>
              {rejected && (
                <Alert
                  type="error"
                  showIcon
                  style={{marginBottom: 16}}
                  message={t("登录已失效，请重新登录。")}
                />
              )}
              {error && <Alert type="error" showIcon style={{marginBottom: 16}} message={error} />}

              <form onSubmit={(event) => void loginWithPassword(event)}>
                <Field label={t("用户名")}>
                  <Input
                    value={username}
                    autoComplete="username"
                    autoFocus
                    onChange={(event) => setUsername(event.target.value)}
                  />
                </Field>
                <div style={{marginTop: 12}}>
                  <Field label={t("密码")}>
                    <Input.Password
                      value={password}
                      autoComplete="current-password"
                      onChange={(event) => setPassword(event.target.value)}
                    />
                  </Field>
                </div>
                <Button type="primary" htmlType="submit" block loading={busy} style={{marginTop: 16}}>
                  {t("登录")}
                </Button>
                {methods?.ldap && (
                  <Button
                    htmlType="button"
                    block
                    loading={ldapBusy}
                    style={{marginTop: 8}}
                    onClick={() => void loginWithLdap()}
                  >
                    {t("用 LDAP 目录账号登录")}
                  </Button>
                )}
              </form>

              <div className="auth-divider">
                <span>{t("或")}</span>
              </div>

              <Button
                block
                loading={ssoBusy}
                disabled={!oidcConfigured}
                icon={<LogIn size={17} />}
                onClick={() => void loginWithOidc()}
              >
                {ssoBusy ? t("正在跳转…") : t("使用企业账号登录")}
              </Button>
              {methods?.oauth && (
                <Button
                  block
                  loading={oauthBusy}
                  style={{marginTop: 8}}
                  onClick={() => void loginWithOauth()}
                >
                  {t("使用 OAuth 账号登录")}
                </Button>
              )}
              {!oidcConfigured && (
                <Typography.Paragraph type="secondary" style={{margin: "10px 0 0", fontSize: 12}}>
                  {t("尚未配置 OIDC 单点登录；管理员可继续使用账号密码登录。")}
                </Typography.Paragraph>
              )}
              <Typography.Paragraph type="secondary" style={{margin: "14px 0 0", fontSize: 12}}>
                {t("API Key 仍保留给脚本与运维自动化使用，不再用于网页登录。")}
              </Typography.Paragraph>
            </Card>
          </div>
        </section>
      </main>
    </div>
  );
}
