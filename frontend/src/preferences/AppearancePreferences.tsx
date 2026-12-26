import {Check} from "lucide-react";
import {RadioGroup, RadioGroupItem, Tabs} from "@prism/ui";
import {usePreferences} from "./Preferences";
import type {FontFamily, Language, Theme} from "./translator";

type PreferenceOption<Value extends string> = {
  value: Value;
  label: string;
  lang?: string;
  description?: string;
};

function PreferenceOptionCard<Value extends string>({option}: {option: PreferenceOption<Value>}) {
  return (
    <label className="appearance-option">
      <RadioGroupItem value={option.value} />
      <span className="appearance-option-copy">
        <span className="appearance-option-label" lang={option.lang}>
          {option.label}
        </span>
        {option.description && <small>{option.description}</small>}
      </span>
      <Check size={17} aria-hidden="true" />
    </label>
  );
}

function PreferenceCards<Value extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: Value;
  options: readonly PreferenceOption<Value>[];
  onChange: (value: Value) => void;
}) {
  return (
    <RadioGroup
      className="appearance-options"
      aria-label={label}
      value={value}
      onValueChange={(next) => {
        if (next) onChange(next as Value);
      }}
    >
      {options.map((option) => (
        <PreferenceOptionCard key={option.value} option={option} />
      ))}
    </RadioGroup>
  );
}

function ThemeGroups({
  label,
  value,
  groups,
  onChange,
}: {
  label: string;
  value: Theme;
  groups: readonly {key: string; label?: string; options: readonly PreferenceOption<Theme>[]}[];
  onChange: (value: Theme) => void;
}) {
  return (
    <RadioGroup
      className="appearance-theme-groups"
      aria-label={label}
      value={value}
      onValueChange={(next) => {
        if (next) onChange(next as Theme);
      }}
    >
      {groups.map((group) => (
        <section key={group.key} className="appearance-group">
          {group.label && <h3>{group.label}</h3>}
          <div className={`appearance-options${group.key === "system" ? " appearance-options-single" : ""}`}>
            {group.options.map((option) => (
              <PreferenceOptionCard key={option.value} option={option} />
            ))}
          </div>
        </section>
      ))}
    </RadioGroup>
  );
}

export function AppearancePreferences() {
  const {t, language, theme, fontFamily, synced, setLanguage, setTheme, setFontFamily} = usePreferences();

  const languageOptions: PreferenceOption<Language>[] = [
    {
      value: "zh-CN",
      label: "简体中文",
      lang: "zh-CN",
      description: t("界面与提示信息使用简体中文。"),
    },
    {
      value: "en",
      label: "English",
      lang: "en",
      description: t("界面与提示信息使用英文。"),
    },
  ];

  const systemThemes: PreferenceOption<Theme>[] = [
    {
      value: "system",
      label: t("跟随系统"),
      description: t("根据系统设置自动切换浅色或深色。"),
    },
  ];

  const lightThemes: PreferenceOption<Theme>[] = [
    {value: "light", label: t("浅色")},
    {value: "warm", label: t("暖阳米白")},
    {value: "solarized-light", label: "Solarized Light"},
    {value: "catppuccin-latte", label: "Catppuccin Latte"},
    {value: "sakura", label: t("樱花粉")},
    {value: "paper", label: t("纸张阅读")},
    {value: "colorblind-safe", label: t("色觉友好")},
    {value: "emerald", label: t("翡翠绿")},
  ];

  const darkThemes: PreferenceOption<Theme>[] = [
    {value: "dark", label: t("深色")},
    {value: "midnight", label: t("深黑蓝")},
    {value: "graphite", label: t("石墨黑")},
    {value: "deep-purple", label: t("深邃紫")},
    {value: "high-contrast", label: t("高对比")},
    {value: "solarized-dark", label: "Solarized Dark"},
    {value: "nord", label: t("Nord 极夜")},
    {value: "dracula", label: "Dracula"},
    {value: "tokyo-night", label: "Tokyo Night"},
    {value: "catppuccin-mocha", label: "Catppuccin Mocha"},
    {value: "forest", label: t("森林绿")},
    {value: "ocean", label: t("海洋蓝")},
    {value: "terminal", label: t("复古终端")},
    {value: "oled", label: t("OLED 纯黑")},
  ];

  const fontOptions: PreferenceOption<FontFamily>[] = [
    {value: "system", label: t("系统默认"), description: t("使用操作系统默认字体。")},
    {value: "inter", label: "Inter", description: t("适合英文与数字界面。")},
    {value: "noto-sans-sc", label: t("思源黑体"), description: t("优化中英文混排。")},
  ];

  const sections = [
    {
      key: "language",
      label: t("语言"),
      content: (
        <div className="appearance-pane">
          <PreferenceCards
            label={t("语言")}
            value={language}
            onChange={setLanguage}
            options={languageOptions}
          />
        </div>
      ),
    },
    {
      key: "theme",
      label: t("主题"),
      content: (
        <div className="appearance-pane">
          <ThemeGroups
            label={t("主题")}
            value={theme}
            onChange={setTheme}
            groups={[
              {key: "system", options: systemThemes},
              {key: "light", label: t("浅色主题"), options: lightThemes},
              {key: "dark", label: t("深色主题"), options: darkThemes},
            ]}
          />
        </div>
      ),
    },
    {
      key: "font",
      label: t("界面字体"),
      content: (
        <div className="appearance-pane">
          <PreferenceCards
            label={t("界面字体")}
            value={fontFamily}
            onChange={setFontFamily}
            options={fontOptions}
          />
        </div>
      ),
    },
  ];

  return (
    <Tabs
      className="settings-preferences"
      lazy
      size="small"
      tabBarExtraContent={
        <span className="appearance-sync-status" role="status">
          <span className={`status-dot${synced ? " is-online" : ""}`} aria-hidden="true" />
          {synced ? t("已同步到服务端") : t("当前只保存在这台设备的浏览器里")}
        </span>
      }
      items={sections.map(({key, label, content}) => ({
        key: `appearance-${key}`,
        label,
        children: content,
      }))}
    />
  );
}
