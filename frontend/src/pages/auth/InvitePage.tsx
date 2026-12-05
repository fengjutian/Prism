import {useEffect, useState} from "react";
import {Link, useNavigate, useSearchParams} from "react-router-dom";
import {Alert, Button, Card} from "../../shared/ui/kit";
import {api} from "../../api";
import {useAuth} from "../../stores/auth";
import {usePreferences} from "../../preferences/Preferences";

/** 登录后要回到邀请页：令牌先存 sessionStorage，登录页读到它再跳回来。 */
export const PENDING_INVITE_KEY = "agent-platform.pendingInvite";

type State = "idle" | "accepting" | "done" | "error";

/**
 * 接受成员邀请。
 *
 * 页面本身是公开的：未登录时把令牌存进 sessionStorage，登录后自动跳回来重试。
 * 接受时 subject 由服务端从登录身份取，前端不提交身份。
 */
export function InvitePage() {
  const {t} = usePreferences();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const token = useAuth((state) => state.token);
  const [state, setState] = useState<State>("idle");
  const [message, setMessage] = useState("");
  const invite = params.get("token") ?? "";

  // biome-ignore lint/correctness/useExhaustiveDependencies: token 是登录态信号，登录后需重新接受邀请
  useEffect(() => {
    if (!invite) {
      setState("error");
      setMessage(t("链接里缺少邀请令牌。"));
      return;
    }

    let alive = true;
    setState("accepting");
    api
      .acceptInvitation(invite)
      .then((result) => {
        if (!alive) return;
        sessionStorage.removeItem(PENDING_INVITE_KEY);
        setMessage(t("已加入租户，角色：{0}。", result.role));
        setState("done");
      })
      .catch((error) => {
        if (!alive) return;
        setMessage(error instanceof Error ? error.message : String(error));
        setState("error");
      });
    return () => {
      alive = false;
    };
  }, [invite, token, t]);

  return (
    <div className="invite-page">
      <Card title={t("接受邀请")} style={{maxWidth: 440, margin: "10vh auto"}}>
        {state === "accepting" && <div role="status">{t("正在接受邀请…")}</div>}
        {state === "idle" && (
          <>
            <Alert type="info" showIcon message={t("正在准备接受邀请…")} />
          </>
        )}
        {state === "done" && (
          <>
            <Alert type="success" showIcon message={message} />
            <Button
              type="primary"
              style={{marginTop: 12}}
              onClick={() => navigate(token ? "/chat" : "/login", {replace: true})}
            >
              {token ? t("进入工作区") : t("去登录")}
            </Button>
          </>
        )}
        {state === "error" && (
          <>
            <Alert type="error" showIcon message={t("邀请无法接受")} description={message} />
            <Link to="/chat" style={{display: "inline-block", marginTop: 12}}>
              {t("返回对话")}
            </Link>
          </>
        )}
      </Card>
    </div>
  );
}
