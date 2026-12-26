import {useId} from "react";
import {Check} from "lucide-react";
import {Tabs} from "@prism/ui";
import {usePreferences} from "./Preferences";

function PreferenceCards<Value extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: Value;
  options: readonly {value: Value; label: string; lang?: string}[];
  onChange: (value: Value) => void;
}) {
  const name = useId();
  return (
    <div className="appearance-options" role="radiogroup" aria-label={label}>
      {options.map((option) => (
        <label className="appearance-option" key={option.value}>
          <input
            type="radio"
            name={name}
            value={option.value}
            checked={value === option.value}
            onChange={() => onChange(option.value)}
          />
          <span lang={option.lang}>{option.label}</span>
          <Check size={17} aria-hidden="true" />
        </label>
      ))}
    </div>
  );
}

export function AppearancePreferences() {
  const {t, language, theme, fontFamily, setLanguage, setTheme, setFontFamily} = usePreferences();
  const sections = [
    {
      key: "language",
      label: t("语言"),
      content: (
        <PreferenceCards
          label={t("语言")}
          value={language}
          onChange={setLanguage}
          options={[
            {value: "zh-CN", label: "简体中文", lang: "zh-CN"},
            {value: "en", label: "English", lang: "en"},
          ]}
        />
      ),
    },
    {
      key: "theme",
      label: t("主题"),
      content: (
        <PreferenceCards
          label={t("主题")}
          value={theme}
          onChange={setTheme}
          options={[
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
            {value: "ocean", label: t("海洋蓝")},
            {value: "sakura", label: t("樱花粉")},
            {value: "terminal", label: t("复古终端")},
            {value: "oled", label: t("OLED 纯黑")},
            {value: "paper", label: t("纸张阅读")},
            {value: "colorblind-safe", label: t("色觉友好")},
          ]}
        />
      ),
    },
    {
      key: "font",
      label: t("界面字体"),
      content: (
        <PreferenceCards
          label={t("界面字体")}
          value={fontFamily}
          onChange={setFontFamily}
          options={[
            {value: "system", label: t("系统默认")},
            {value: "inter", label: "Inter"},
            {value: "noto-sans-sc", label: t("思源黑体")},
          ]}
        />
      ),
    },
  ];
  return (
    <Tabs
      className="settings-preferences"
      lazy
      size="small"
      items={sections.map(({key, label, content}) => ({
        key: `appearance-${key}`,
        label,
        children: content,
      }))}
    />
  );
}
