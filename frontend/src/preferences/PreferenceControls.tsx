import {usePreferences} from "./Preferences";
import {parseTheme} from "./translator";
import {Select} from "@prism/ui";
import "./preferences.css";

export function PreferenceControls() {
  const {language, theme, fontFamily, t, setLanguage, setTheme, setFontFamily} = usePreferences();
  return (
    <div className="preference-controls">
      <Select
        label={t("语言")}
        value={language}
        items={[
          {value: "zh-CN", label: "简体中文", lang: "zh-CN"},
          {value: "en", label: "English", lang: "en"},
        ]}
        onValueChange={(value) => setLanguage(value === "en" ? "en" : "zh-CN")}
      />
      <Select
        label={t("主题")}
        value={theme}
        items={[
          {value: "system", label: t("跟随系统")},
          {value: "light", label: t("浅色")},
          {value: "dark", label: t("深色")},
          {value: "midnight", label: t("深黑蓝")},
          {value: "graphite", label: t("石墨黑")},
          {value: "warm", label: t("暖阳米白")},
          {value: "deep-purple", label: t("深邃紫")},
          {value: "high-contrast", label: t("高对比")},
        ]}
        onValueChange={(value) => setTheme(parseTheme(value) ?? "system")}
      />
      <Select
        label={t("界面字体")}
        value={fontFamily}
        items={[
          {value: "system", label: t("系统默认")},
          {value: "inter", label: "Inter"},
          {value: "noto-sans-sc", label: t("思源黑体")},
        ]}
        onValueChange={(value) =>
          setFontFamily(value === "inter" || value === "noto-sans-sc" ? value : "system")
        }
      />
    </div>
  );
}
