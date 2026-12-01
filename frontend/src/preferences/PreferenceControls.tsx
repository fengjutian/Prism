import {usePreferences} from "./Preferences";
import "./preferences.css";

export function PreferenceControls() {
  const {language,theme,t,setLanguage,setTheme}=usePreferences();
  return <div className="preference-controls">
    <select aria-label={t("语言")} value={language}
      onChange={event=>setLanguage(event.target.value==="en"?"en":"zh-CN")}>
      <option value="zh-CN" lang="zh-CN">简体中文</option>
      <option value="en" lang="en">English</option>
    </select>
    <select aria-label={t("主题")} value={theme} onChange={event=>{
      const value=event.target.value;
      setTheme(value==="light" || value==="dark" ? value : "system");
    }}>
      <option value="system">{t("跟随系统")}</option>
      <option value="light">{t("浅色")}</option>
      <option value="dark">{t("深色")}</option>
    </select>
  </div>;
}
