import {isPalette, type PaletteTheme} from "./theme/palette";
import {createInstance} from "i18next";
import {english} from "./english";

export type Language = "zh-CN" | "en";
export type Theme =
  | PaletteTheme
  | "light"
  | "dark"
  | "midnight"
  | "graphite"
  | "warm"
  | "deep-purple"
  | "high-contrast"
  | "solarized-light"
  | "solarized-dark"
  | "nord"
  | "dracula"
  | "tokyo-night"
  | "catppuccin-latte"
  | "catppuccin-mocha"
  | "forest"
  | "emerald"
  | "ocean"
  | "sakura"
  | "terminal"
  | "oled"
  | "paper"
  | "colorblind-safe"
  | "system";
const THEMES: readonly Theme[] = [
  "system",
  "light",
  "dark",
  "midnight",
  "graphite",
  "warm",
  "deep-purple",
  "high-contrast",
  "solarized-light",
  "solarized-dark",
  "nord",
  "dracula",
  "tokyo-night",
  "catppuccin-latte",
  "catppuccin-mocha",
  "forest",
  "emerald",
  "ocean",
  "sakura",
  "terminal",
  "oled",
  "paper",
  "colorblind-safe",
];

/** 把 localStorage / 服务端偏好里的任意值收敛成合法主题；不认识的值返回 null。 */
export function parseTheme(value: unknown): Theme | null {
  if (isPalette(value)) return value;
  return typeof value === "string" && (THEMES as readonly string[]).includes(value) ? (value as Theme) : null;
}
export type FontFamily = "system" | "inter" | "noto-sans-sc";
export type Translate = (text: string, ...values: unknown[]) => string;

// 内置词表同步初始化，供 React 组件和 store 在首次调用时使用。
const i18n = createInstance();
void i18n.init({
  lng: "zh-CN",
  supportedLngs: ["zh-CN", "en"],
  fallbackLng: false,
  load: "currentOnly",
  initAsync: false,
  keySeparator: false,
  nsSeparator: false,
  resources: {
    "zh-CN": {translation: {}},
    en: {translation: Object.fromEntries(english)},
  },
});

function translator(language: Language): Translate {
  const translate = i18n.getFixedT(language);
  return (text, ...values) => {
    // 现有词表使用中文原文和 {0} 占位符。
    const message = translate(text, {defaultValue: text, skipInterpolation: true});
    return values.length
      ? message.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)]))
      : message;
  };
}

const translators = {"zh-CN": translator("zh-CN"), en: translator("en")};

/** 供 store、事件回调等非 React 代码使用的当前翻译函数（随语言切换更新）。 */
export let tr: Translate = translators["zh-CN"];

/** 切换当前翻译函数。语言切换时由 Provider 调用。 */
export function setTranslator(language: Language): void {
  tr = translators[language];
}

/** 取某个语言的翻译函数。 */
export function translatorFor(language: Language): Translate {
  return translators[language];
}
