import {useEffect, useRef, useState} from "react";
import {useNavigate} from "react-router-dom";
import {Alert, Button, Card, Spin, Typography} from "../../shared/ui/kit";
import {usePreferences} from "../../preferences/Preferences";
import {finishOidcLogin, startOidcLogin} from "../../auth/oidc";
import type {OidcLoginResult} from "../../auth/oidc";
import {useAuth} from "../../stores/auth";

/** React StrictMode 会重复执行 effect，而授权码只能兑换一次：按 code 复用同一个 Promise。 */
const exchanges = new Map<string, Promise<OidcLoginResult>>();

function exchange(code: string, state: string, params: URLSearchParams) {
  const key = `${code}.${state}`;
  let task = exchanges.get(key);
  if (!task) {
    task = finishOidcLogin(params);
    exchanges.set(key, task);
    task.catch(() => {
      /* 失败后允许用户重新发起登录 */
    });
  }
  return task;
}

export function OidcCallbackPage() {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const signIn = useAuth((state) => state.signInWithToken);
  const [error, setError] = useState("");
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code") ?? "";
    const state = params.get("state") ?? "";
    (async () => {
      try {
        const {accessToken, returnTo} = await exchange(code, state, params);
        const ok = await signIn(accessToken);
        navigate(ok ? returnTo : "/login", {replace: true});
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : String(reason));
      }
    })();
  }, [navigate, signIn]);

  if (!error)
    return (
      <div className="boot">
        <Spin size="large" />
      </div>
    );

  return (
    <div className="shell">
      <main>
        <section className="chat">
          <div className="welcome">
            <Card style={{width: "min(480px,calc(100vw - 40px))", textAlign: "left"}}>
              <Typography.Title level={3} style={{marginTop: 0}}>
                {t("登录未完成")}
              </Typography.Title>
              <Alert
                type="error"
                showIcon
                message={t("无法完成 OIDC 登录")}
                description={error}
                style={{marginBottom: 16}}
              />
              <Button type="primary" onClick={() => void startOidcLogin("/chat")}>
                {t("重新登录")}
              </Button>
            </Card>
          </div>
        </section>
      </main>
    </div>
  );
}
