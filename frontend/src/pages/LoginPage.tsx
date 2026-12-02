import {useState} from "react";
import {Navigate} from "react-router-dom";
import {LogIn} from "lucide-react";
import {Alert, Button, Card, Typography} from "../shared/ui/kit";
import {PreferenceControls} from "../preferences/PreferenceControls";
import {usePreferences} from "../preferences/Preferences";
import {getOidcConfig, startOidcLogin} from "../auth/oidc";
import {useAuth} from "../stores/auth";

export function LoginPage() {
  const {t}=usePreferences();
  const token=useAuth((state)=>state.token);
  const rejected=useAuth((state)=>state.rejected);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const configured=getOidcConfig()!==null;

  if(token) return <Navigate to="/chat" replace/>;

  async function login() {
    setBusy(true);
    setError("");
    try {
      await startOidcLogin("/chat");
    } catch (reason) {
      setBusy(false);
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return <div className="shell">
    <div className="auth-preferences"><PreferenceControls/></div>
    <main>
      <section className="chat"><div className="welcome">
        <Card style={{width:"min(440px,calc(100vw - 40px))",textAlign:"left"}}>
          <Typography.Title level={3} style={{marginTop:0}}>{t("登录 Agent Platform")}</Typography.Title>
          <Typography.Paragraph type="secondary">
            {t("使用企业统一身份（OIDC）登录；登录成功后由后端校验 token 并加载你的租户与角色。")}
          </Typography.Paragraph>
          {rejected && <Alert type="error" showIcon style={{marginBottom:16}}
            message={t("登录已失效，请重新登录。")}/>}
          {!configured && <Alert type="warning" showIcon style={{marginBottom:16}}
            message={t("尚未配置 OIDC 单点登录")}
            description={t("请设置前端环境变量 VITE_OIDC_ISSUER 与 VITE_OIDC_CLIENT_ID，并在 IdP 注册回调地址 /auth/callback。")}/>}
          {error && <Alert type="error" showIcon style={{marginBottom:16}} message={error}/>}
          <Button type="primary" block loading={busy} disabled={!configured}
            icon={<LogIn size={17}/>} onClick={()=>void login()}>
            {busy?t("正在跳转…"):t("使用企业账号登录")}
          </Button>
          <Typography.Paragraph type="secondary" style={{margin:"14px 0 0",fontSize:12}}>
            {t("API Key 仍保留给脚本与运维自动化使用，不再用于网页登录。")}
          </Typography.Paragraph>
        </Card>
      </div></section>
    </main>
  </div>;
}
