import {useState} from "react";
import type {FormEvent} from "react";
import {Navigate, useNavigate} from "react-router-dom";
import {Alert, Button, Card, Field, Input, Typography} from "../shared/ui/kit";
import {PreferenceControls} from "../preferences/PreferenceControls";
import {usePreferences} from "../preferences/Preferences";
import {useAuth} from "../stores/auth";
import {useUi} from "../stores/ui";

export function LoginPage() {
  const {t}=usePreferences();
  const navigate=useNavigate();
  const apiKey=useAuth((state)=>state.apiKey);
  const rejected=useAuth((state)=>state.rejected);
  const signIn=useAuth((state)=>state.signIn);
  const [busy,setBusy]=useState(false);
  const [key,setKey]=useState("");
  const [error,setError]=useState("");

  if(apiKey) return <Navigate to="/chat" replace/>;

  async function submit(event:FormEvent) {
    event.preventDefault();
    if(!key.trim()) { setError(t("请输入 API Key")); return; }
    setError("");
    setBusy(true);
    try {
      if(await signIn(key)) navigate("/chat",{replace:true});
    } catch(err) {
      useUi.getState().handle(err);
    } finally {
      setBusy(false);
    }
  }

  return <div className="shell">
    <div className="auth-preferences"><PreferenceControls/></div>
    <main>
      <section className="chat"><div className="welcome">
        <Card style={{width:"min(420px,calc(100vw - 40px))",textAlign:"left"}}>
          <Typography.Title level={3} style={{marginTop:0}}>{t("输入 API Key 继续")}</Typography.Title>
          <Typography.Paragraph type="secondary">
            {t("后端已默认开启认证。首次启动时，管理密钥会打印在服务日志里（形如")} <code>oak_...</code>.
          </Typography.Paragraph>
          {rejected && <Alert type="error" showIcon style={{marginBottom:16}}
            message={t("API Key 无效或已停用，请重新输入。")}/>}
          <form onSubmit={submit}>
            <Field label={t("API Key")} error={error||undefined}>
              <Input.Password autoFocus placeholder="oak_..." autoComplete="off" className="key-input"
                value={key} onChange={(event)=>setKey(event.target.value)}/>
            </Field>
            <Button type="primary" htmlType="submit" block loading={busy}
              style={{marginTop:16}}>{t("进入")}</Button>
          </form>
        </Card>
      </div></section>
    </main>
  </div>;
}
