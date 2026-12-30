import {RadioGroup, RadioGroupItem} from "@prism/ui";
import {Check, Monitor, Moon, Sun} from "lucide-react";
import {usePreferences} from "./Preferences";
import {parseTheme, type Theme} from "./translator";
import "./ThemePicker.css";

type Choice = {value: Theme; label: string};

export function ThemePicker() {
  const {theme, setTheme, t} = usePreferences();
  const lightThemes: Choice[] = [
    {value: "light", label: t("浅色")},
    {value: "warm", label: t("暖阳米白")},
    {value: "solarized-light", label: "Solarized Light"},
    {value: "catppuccin-latte", label: "Catppuccin Latte"},
    {value: "sakura", label: t("樱花粉")},
    {value: "paper", label: t("纸张阅读")},
    {value: "colorblind-safe", label: t("色觉友好")},
    {value: "emerald", label: t("翡翠绿")},
  ];

  const darkThemes: Choice[] = [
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

  const groups = [
    {label: t("浅色主题"), Icon: Sun, options: lightThemes},
    {label: t("深色主题"), Icon: Moon, options: darkThemes},
  ];
  const selected = [...lightThemes, ...darkThemes].find((option) => option.value === theme);
  return (
    <div className="theme-picker">
      <RadioGroup
        className="theme-choices"
        aria-label={t("主题")}
        value={theme}
        onValueChange={(value) => {
          const next = parseTheme(value);
          if (next) setTheme(next);
        }}
      >
        <label className="theme-auto">
          <Monitor size={19} aria-hidden="true" />
          <span>
            {t("跟随系统")}
            <small>{t("根据系统设置自动切换浅色或深色。")}</small>
          </span>
          <RadioGroupItem value="system" />
        </label>
        {groups.map(({label, Icon, options}) => (
          <section key={label}>
            <h3>
              <Icon size={15} aria-hidden="true" />
              {label}
            </h3>
            <div className="theme-row">
              {options.map(({value, label}) => (
                <label key={value} className="theme-choice" title={label}>
                  <RadioGroupItem value={value} aria-label={label} />
                  <span className="prism-palette" data-theme={value} aria-hidden="true">
                    {theme === value && <Check size={15} strokeWidth={3} />}
                  </span>
                  <span className="theme-caption">{label}</span>
                </label>
              ))}
            </div>
          </section>
        ))}
      </RadioGroup>
      <div className="theme-preview" aria-hidden="true">
        <div className="theme-bar">
          <i />
          <i />
          <i />
          <strong>Prism</strong>
        </div>
        <div className="theme-workspace">
          <div className="theme-rail">
            <b />
            <b />
            <b />
            <b />
          </div>
          <div className="theme-canvas">
            <strong>{selected?.label ?? t("跟随系统")}</strong>
            <b />
            <b />
            <span>
              <Check size={14} />
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
