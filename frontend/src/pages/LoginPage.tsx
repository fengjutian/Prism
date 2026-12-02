import {useState} from "react";
import {Navigate, useNavigate} from "react-router-dom";
import {Alert, Button, Card, Form, Input, Typography} from "../shared/ui/kit";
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

  if(apiKey) return <Navigate to="/chat" replace/>;

  async function submit(values:{key:string}) {
    setBusy(true);
    try {
      if(await signIn(values.key)) navigate("/chat",{replace:true});
    } catch(error) {
      useUi.getState().handle(error);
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
          <Form layout="vertical" onFinish={submit} requiredMark={false}>
            <Form.Item name="key" label={t("API Key")}
              rules={[{required:true,message:t("请输入 API Key")}]}>
              <Input.Password autoFocus placeholder="oak_..." autoComplete="off" className="key-input"/>
            </Form.Item>
            <Button type="primary" htmlType="submit" block loading={busy}>{t("进入")}</Button>
          </Form>
        </Card>
      </div></section>
    </main>
  </div>;
}
