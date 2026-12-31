import {useState, type CSSProperties} from "react";
import {paletteParts, paletteTokens, type Mode} from "./palette";
import {Button, Input, RadioGroup, RadioGroupItem} from "@prism/ui";
import {Check, Monitor, Moon, Sun} from "lucide-react";
import {usePreferences} from "../Preferences";
import {parseTheme, type Theme} from "../translator";
import "./ThemePicker.css";

type Choice = {value: Theme; label: string};

export function ThemePicker() {
  const {theme, setTheme, t, isDark} = usePreferences();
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
  const colors = [
    {color: "#2563eb", label: t("晴空蓝")},
    {color: "#0284c7", label: t("冰川蓝")},
    {color: "#4945cf", label: t("靛蓝")},
    {color: "#84659e", label: t("雾霭紫")},
    {color: "#9333ea", label: t("薰衣草紫")},
    {color: "#ce3975", label: t("玫瑰粉")},
    {color: "#d94340", label: t("珊瑚红")},
    {color: "#e26724", label: t("蜜桃橙")},
    {color: "#d59912", label: t("琥珀金")},
    {color: "#72a63e", label: t("青提绿")},
    {color: "#658367", label: t("鼠尾草绿")},
    {color: "#218251", label: t("松叶绿")},
    {color: "#0d9488", label: t("薄荷青")},
    {color: "#996847", label: t("摩卡棕")},
    {color: "#64748b", label: t("云雾灰")},
    {color: "#262626", label: t("极简黑白")},
    {color: "#15376b", label: t("深海蓝")},
    {color: "#00667d", label: t("孔雀蓝")},
    {color: "#7892f8", label: t("矢车菊蓝")},
    {color: "#67275f", label: t("桑葚紫")},
    {color: "#c346c6", label: t("兰花紫")},
    {color: "#c9859c", label: t("藕荷粉")},
    {color: "#991538", label: t("石榴红")},
    {color: "#b64a2c", label: t("赤陶橙")},
    {color: "#f4cc18", label: t("向日葵黄")},
    {color: "#787c18", label: t("橄榄绿")},
    {color: "#49cc65", label: t("嫩芽绿")},
    {color: "#005849", label: t("孔雀绿")},
    {color: "#15cbd7", label: t("碧波青")},
    {color: "#ae7625", label: t("焦糖棕")},
    {color: "#857b71", label: t("岩石灰")},
    {color: "#263d4b", label: t("墨蓝灰")},
  ];
  const palette = paletteParts(theme);
  const mode: Mode = palette?.mode ?? (theme === "system" ? "system" : isDark ? "dark" : "light");
  const active = colors.find((item) => item.color === palette?.color);
  const [draft, setDraft] = useState<string | null>(null);
  const custom = draft ?? palette?.color ?? "#386735";
  const modes = [
    {value: "system", label: t("跟随系统"), Icon: Monitor},
    {value: "light", label: t("浅色"), Icon: Sun},
    {value: "dark", label: t("深色"), Icon: Moon},
  ] as const;
  function choose(value: unknown) {
    const next = parseTheme(value);
    if (next) {
      setDraft(null);
      setTheme(next);
    }
  }
  const selected = [...lightThemes, ...darkThemes].find((option) => option.value === theme);
  return (
    <div className="theme-picker">
      <div className="theme-toolbar">
        <RadioGroup
          className="theme-modes"
          aria-label={t("外观模式")}
          value={mode}
          onValueChange={(next) => choose(palette ? `${next}:${palette.color}` : next)}
        >
          {modes.map(({value, label, Icon}) => (
            <label key={value} className="theme-mode">
              <RadioGroupItem value={value} />
              <Icon size={15} aria-hidden="true" />
              {label}
            </label>
          ))}
        </RadioGroup>
        <Button onClick={() => choose("system")}>{t("恢复默认")}</Button>
      </div>
      <div className="theme-basics">
        <h3>
          {t("基础颜色")}
          <small>{active?.label ?? palette?.color}</small>
        </h3>
        <RadioGroup
          aria-label={t("基础颜色")}
          className="theme-row"
          value={active?.color ?? ""}
          onValueChange={(color) => choose(`${mode}:${color}`)}
        >
          {colors.map(({color, label}) => (
            <label key={color} className="theme-choice" title={label}>
              <RadioGroupItem aria-label={label} value={color} />
              <span
                className="prism-palette"
                style={paletteTokens(color, isDark) as CSSProperties}
                aria-hidden="true"
              >
                {color === active?.color && <Check size={15} strokeWidth={3} />}
              </span>
            </label>
          ))}
        </RadioGroup>
        <div className="theme-custom">
          <Input
            type="color"
            aria-label={t("自定义颜色")}
            value={custom}
            onChange={(event) => setDraft(event.target.value)}
          />
          <span>{t("自定义颜色")}</span>
          <code>{custom.toUpperCase()}</code>
          <Button disabled={custom === palette?.color} onClick={() => choose(`${mode}:${custom}`)}>
            {t("应用颜色")}
          </Button>
        </div>
      </div>
      <RadioGroup className="theme-choices" aria-label={t("经典主题")} value={theme} onValueChange={choose}>
        <div className="theme-heading">
          <strong>{t("经典主题")}</strong>
          <small>{t("经典主题使用固定明暗模式。")}</small>
        </div>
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
      <div
        className="theme-preview"
        aria-hidden="true"
        style={draft ? (paletteTokens(draft, isDark) as CSSProperties) : undefined}
      >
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
            <strong>{draft ?? active?.label ?? palette?.color ?? selected?.label ?? t("跟随系统")}</strong>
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
