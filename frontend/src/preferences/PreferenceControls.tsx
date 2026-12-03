import {usePreferences} from "./Preferences";
import {Select} from "../shared/ui/shadcn";
import "./preferences.css";

export function PreferenceControls() {
  const {language,theme,t,setLanguage,setTheme}=usePreferences();
  return <div className="preference-controls">
    <Select label={t("语言")} value={language}
      items={[{value:"zh-CN",label:"简体中文",lang:"zh-CN"},{value:"en",label:"English",lang:"en"}]}
      onValueChange={(value)=>setLanguage(value==="en"?"en":"zh-CN")}/>
    <Select label={t("主题")} value={theme}
      items={[{value:"system",label:t("跟随系统")},{value:"light",label:t("浅色")},{value:"dark",label:t("深色")}]}
      onValueChange={(value)=>setTheme(value==="light"||value==="dark"?value:"system")}/>
  </div>;
}
