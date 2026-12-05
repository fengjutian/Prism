import {useEffect, useState} from "react";
import {Link, useNavigate, useSearchParams} from "react-router-dom";
import {Alert, Card, Spin} from "../../shared/ui/kit";
import {api} from "../../api";
import {useAuth} from "../../stores/auth";
import {usePreferences} from "../../preferences/Preferences";

/**
 * OAuth 授权码回调页。
 *
 * 服务端只做「兑换 + 验 state」，浏览器这边拿到会话令牌后与密码登录走同一条路：
 * `signInWithToken` 把 token 放进 sessionStorage，再跳到 state 里的 next。
 */
export function OAuthCallbackPage() {
  const {t} = usePreferences();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const signInWithToken = useAuth((state) => state.signInWithToken);
  const [error, setError] = useState("");

  useEffect(() => {
    const code = params.get("code") ?? "";
    const state = params.get("state") ?? "";
    const denied = params.get("error");
    if (denied) {
      setError(params.get("error_description") || denied);
      return;
    }
    if (!code || !state) {
      setError(t("回调缺少 code 或 state。"));
      return;
    }
    let alive = true;
    void api
      .oauthCallback(code, state)
      .then(async (result) => {
        const ok = await signInWithToken(result.access_token);
        if (!alive) return;
        if (ok) navigate(result.next || "/chat", {replace: true});
        else setError(t("登录会话未能生效，请重试。"));
      })
      .catch((reason) => {
        if (alive) setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      alive = false;
    };
  }, [navigate, params, signInWithToken, t]);

  return (
    <div className="shell">
      <main>
        <section className="chat">
          <div className="welcome">
            <Card style={{width: "min(440px,calc(100vw - 40px))", textAlign: "left"}}>
              {error ? (
                <Alert
                  type="error"
                  showIcon
                  message={t("OAuth 登录失败")}
                  description={error}
                  action={<Link to="/login">{t("返回登录")}</Link>}
                />
              ) : (
                <div role="status" style={{display: "flex", gap: 12, alignItems: "center"}}>
                  <Spin />
                  <span>{t("正在完成登录…")}</span>
                </div>
              )}
            </Card>
          </div>
        </section>
      </main>
    </div>
  );
}
