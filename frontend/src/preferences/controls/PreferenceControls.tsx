import {paletteParts} from "../theme/palette";
import {usePreferences} from "../Preferences";
import {parseTheme} from "../translator";
import {Select} from "@prism/ui";
import "./preferences.css";

export function PreferenceControls() {
  const {language, theme, fontFamily, t, setLanguage, setTheme, setFontFamily} = usePreferences();
  const palette = paletteParts(theme);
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
        value={palette?.mode ?? theme}
        items={[
          {value: "system", label: t("跟随系统")},
          {value: "light", label: t("浅色")},
          {value: "dark", label: t("深色")},
          {value: "midnight", label: t("深黑蓝")},
          {value: "graphite", label: t("石墨黑")},
          {value: "warm", label: t("暖阳米白")},
          {value: "deep-purple", label: t("深邃紫")},
          {value: "high-contrast", label: t("高对比")},
          {value: "solarized-light", label: "Solarized Light"},
          {value: "solarized-dark", label: "Solarized Dark"},
          {value: "nord", label: t("Nord 极夜")},
          {value: "dracula", label: "Dracula"},
          {value: "tokyo-night", label: "Tokyo Night"},
          {value: "catppuccin-latte", label: "Catppuccin Latte"},
          {value: "catppuccin-mocha", label: "Catppuccin Mocha"},
          {value: "forest", label: t("森林绿")},
          {value: "emerald", label: t("翡翠绿")},
          {value: "ocean", label: t("海洋蓝")},
          {value: "sakura", label: t("樱花粉")},
          {value: "terminal", label: t("复古终端")},
          {value: "oled", label: t("OLED 纯黑")},
          {value: "paper", label: t("纸张阅读")},
          {value: "colorblind-safe", label: t("色觉友好")},
        ]}
        onValueChange={(value) => {
          const next = parseTheme(value) ?? "system";
          setTheme(
            palette && (next === "system" || next === "dark" || next === "light")
              ? (parseTheme(`${next}:${palette.color}`) ?? next)
              : next,
          );
        }}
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
