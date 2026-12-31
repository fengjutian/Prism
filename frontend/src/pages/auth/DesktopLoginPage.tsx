import {useEffect, useState} from "react";
import type {FormEvent} from "react";
import {Navigate, useNavigate} from "react-router-dom";
import {ArrowRight, Database, LogIn, Server, ShieldCheck, Sparkles, Workflow} from "lucide-react";
import {Alert, Button, FormItem, Input} from "@prism/ui";
import {PreferenceControls} from "../../preferences/controls/PreferenceControls";
import {usePreferences} from "../../preferences/Preferences";
import {getOidcConfig, startOidcLogin} from "../../auth/oidc";
import {api} from "../../api";
import {useAuth} from "../../stores/auth";
import {BrandMark} from "../../desktop/BrandMark";
import {useServerStatus} from "../../desktop/useServerStatus";
import {loadClientInfo, shouldPromptForServer} from "../../desktop/runtime";
import {FirstRunSetup} from "./FirstRunSetup";
import {serverAddress} from "../../client/config";
import {ServerSettingsDialog} from "../../features/client/ServerSettingsDialog";

/**
 * Client-first sign-in screen. Kept separate from the legacy LoginPage so the
 * desktop shell can evolve without destabilising existing auth tests/flows.
 */
export function DesktopLoginPage() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const token = useAuth((state) => state.token);
  const rejected = useAuth((state) => state.rejected);
  const signInWithToken = useAuth((state) => state.signInWithToken);
  const server = useServerStatus();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [ssoBusy, setSsoBusy] = useState(false);
  const [error, setError] = useState("");
  const [firstConnection, setFirstConnection] = useState(false);
  const [serverOpen, setServerOpen] = useState(false);
  const [setupAddress, setSetupAddress] = useState("");
  const [setupNotice, setSetupNotice] = useState("");
  const [clientVersion, setClientVersion] = useState("");
  const oidcConfigured = getOidcConfig() !== null;
  const needsSetup = Boolean(setupAddress) && setupAddress === server.address;
  const version = clientVersion || server.version;

  useEffect(() => {
    let alive = true;
    void loadClientInfo()
      .then((info) => {
        if (!alive || !info) return;
        setClientVersion(info.version);
        if (shouldPromptForServer(info)) {
          setFirstConnection(true);
          setServerOpen(true);
        }
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (server.status !== "online") return;
    let active = true;
    void api.setupStatus().then(
      (status) => {
        if (active)
          setSetupAddress(
            status.auth_enabled && !status.initialized && !status.password_login_available
              ? server.address
              : "",
          );
      },
      () => {
        if (active) setSetupAddress("");
      },
    );
    return () => {
      active = false;
    };
  }, [server.status, server.address]);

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
      if (ok) navigate("/chat", {replace: true});
      else setError(t("用户名或密码不正确"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function enterAfterSetup(accessToken: string) {
    if (serverAddress() !== server.address) return;
    setSetupAddress("");
    setPassword("");
    if (await signInWithToken(accessToken)) {
      navigate("/chat", {replace: true});
    } else {
      setSetupNotice(t("管理员已创建，请使用新账号登录。"));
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
    <div className="login-screen">
      <section className="login-visual">
        <div className="login-grid" aria-hidden="true" />
        <header className="login-visual-brand">
          <BrandMark size={38} />
          <div>
            <strong>Prism</strong>
            <small>DESKTOP CLIENT</small>
          </div>
        </header>
        <div className="login-hero">
          <span className="login-eyebrow">
            <Sparkles size={14} />
            {t("企业级智能体工作台")}
          </span>
          <LoginHighlights />
          <ul className="login-features">
            <li>
              <Workflow size={17} />
              <span>
                <strong>{t("多智能体协作")}</strong>
                <small>{t("分工协同，共同完成复杂任务。")}</small>
              </span>
            </li>
            <li>
              <Database size={17} />
              <span>
                <strong>{t("知识与记忆")}</strong>
                <small>{t("沉淀团队经验，让智能体越用越懂你。")}</small>
              </span>
            </li>
            <li>
              <ShieldCheck size={17} />
              <span>
                <strong>{t("安全与治理")}</strong>
                <small>{t("权限可控，过程透明，操作可追溯。")}</small>
              </span>
            </li>
          </ul>
        </div>
        {version && (
          <footer className="login-visual-footer">
            <span>v{version}</span>
          </footer>
        )}
      </section>

      <section className="login-panel">
        <div className="login-panel-tools">
          <PreferenceControls />
        </div>
        <div className="login-card-wrap">
          <div className="login-card">
            <header className="login-card-head">
              <span className="login-card-icon">
                <LogIn size={20} />
              </span>
              <div>
                <h2>{needsSetup ? t("首次启动设置") : t("欢迎回来")}</h2>
                <p>{needsSetup ? t("为这台服务器创建首个管理员账号。") : t("登录到你的 Agent 工作区")}</p>
              </div>
            </header>

            {rejected && (
              <Alert
                type="error"
                showIcon
                style={{marginBottom: 16}}
                message={t("登录已失效，请重新登录。")}
              />
            )}
            {error && (
              <>
                <Alert type="error" showIcon style={{marginBottom: 8}} message={error} />
                <Button type="button" className="login-inline-link" onClick={() => setServerOpen(true)}>
                  {t("连接失败？检查服务器地址")}
                  <ArrowRight size={13} />
                </Button>
              </>
            )}

            {needsSetup ? (
              <FirstRunSetup
                key={server.address}
                address={server.address}
                onCreated={enterAfterSetup}
                onAlreadyInitialized={() => {
                  setSetupAddress("");
                  setSetupNotice(t("服务器已完成初始化，请登录。"));
                }}
              />
            ) : (
              <>
                {setupNotice && <Alert type="info" message={setupNotice} />}
                <form onSubmit={(event) => void loginWithPassword(event)}>
                  <FormItem label={t("用户名")}>
                    <Input
                      value={username}
                      aria-label={t("用户名")}
                      autoComplete="username"
                      autoFocus
                      size="large"
                      placeholder={t("请输入用户名")}
                      onChange={(event) => setUsername(event.target.value)}
                    />
                  </FormItem>
                  <div style={{marginTop: 14}}>
                    <FormItem label={t("密码")}>
                      <Input.Password
                        value={password}
                        aria-label={t("密码")}
                        autoComplete="current-password"
                        size="large"
                        placeholder={t("请输入密码")}
                        onChange={(event) => setPassword(event.target.value)}
                      />
                    </FormItem>
                  </div>
                  <Button type="primary" htmlType="submit" block loading={busy} style={{marginTop: 18}}>
                    {t("登录")}
                  </Button>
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
                {!oidcConfigured && (
                  <p className="login-hint">{t("尚未配置 OIDC 单点登录；管理员可继续使用账号密码登录。")}</p>
                )}
              </>
            )}
          </div>

          <Button type="button" className="login-server" onClick={() => setServerOpen(true)}>
            <span className={`status-dot is-${server.status}`} aria-hidden="true" />
            <Server size={13} aria-hidden="true" />
            <span>{server.address}</span>
            <em>
              {server.status === "online"
                ? t("已连接")
                : server.status === "checking"
                  ? t("连接中")
                  : t("未连接")}
            </em>
          </Button>
          <p className="login-footnote">{t("API Key 仍保留给脚本与运维自动化使用，不再用于客户端登录。")}</p>
        </div>
      </section>
      <ServerSettingsDialog
        firstConnection={firstConnection}
        open={serverOpen}
        onOpenChange={setServerOpen}
      />
    </div>
  );
}

function LoginHighlights() {
  const {t} = usePreferences();
  const [active, setActive] = useState(0);
  const slides = [
    [t("让智能协作，成为工作日常。"), t("在 Prism，连接知识、工具与智能体，让想法真正落地。")],
    [t("一个工作台，无限可能。"), t("从灵感到执行，构建属于你的智能工作空间。")],
    [t("连接企业知识，释放智能生产力。"), t("统一管理智能体、工作流与企业知识，让 AI 融入业务。")],
  ];
  const count = slides.length;

  useEffect(() => {
    const timer = window.setInterval(() => setActive((index) => (index + 1) % count), 8000);
    return () => window.clearInterval(timer);
  }, [count]);

  return (
    <div className="login-highlights">
      {slides.map(([title, description], index) => (
        <div key={index} aria-hidden={index !== active}>
          <h1>{title}</h1>
          <p>{description}</p>
        </div>
      ))}
    </div>
  );
}
