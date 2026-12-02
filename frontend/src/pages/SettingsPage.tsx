import {Alert, Card, Typography} from "../shared/ui/kit";
import {PreferenceControls} from "../preferences/PreferenceControls";
import {usePreferences} from "../preferences/Preferences";

/**
 * 偏好设置页。
 *
 * 语言与主题不再只存在浏览器里：登录后它们会同步到服务端，
 * 换设备登录也会跟着走。没登录（或服务端不可用）时仍然退回本地存储。
 */
export function SettingsPage() {
  const {t,synced}=usePreferences();
  return <div className="workspace-page">
    <Card size="small" className="preferences-card">
      <div className="stack">
        <Typography.Paragraph type="secondary">
          {t("语言与主题会保存到服务端，换设备登录也会跟着走。")}
        </Typography.Paragraph>
        <PreferenceControls/>
        <Alert type={synced?"success":"info"} showIcon
          message={synced?t("已同步到服务端"):t("当前只保存在这台设备的浏览器里")}/>
      </div>
    </Card>
  </div>;
}
