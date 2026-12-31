import {paletteParts, paletteTokens, type PaletteTheme} from "./theme/palette";
import {createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState} from "react";
import type {ReactNode} from "react";
import {api} from "../api";
import {useAuth} from "../stores/auth";
import {setTranslator, translatorFor} from "./translator";
import type {FontFamily, Language, Theme, Translate} from "./translator";
import {parseTheme} from "./translator";
const LANGUAGE_KEY = "agent-platform.language";
const THEME_KEY = "agent-platform.theme";
const FONT_FAMILY_KEY = "agent-platform.font-family";
const HIDDEN_NAV_ITEMS_KEY = "agent-platform.hidden-nav-items";
const SYSTEM_THEME = "(prefers-color-scheme: dark)";
/** 服务端偏好表里的键名：按身份存，键名限长 120。 */
const REMOTE_LANGUAGE = "language";
const REMOTE_THEME = "theme";
const REMOTE_FONT_FAMILY = "font_family";
const REMOTE_HIDDEN_NAV_ITEMS = "hidden_nav_items";

function readPreference(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function savePreference(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* Session preferences still work. */
  }
}

function initialLanguage(): Language {
  return readPreference(LANGUAGE_KEY) === "en" ? "en" : "zh-CN";
}

function initialTheme(): Theme {
  return parseTheme(readPreference(THEME_KEY)) ?? "system";
}

function parseFontFamily(value: unknown): FontFamily {
  return value === "inter" || value === "noto-sans-sc" ? value : "system";
}

function initialFontFamily(): FontFamily {
  return parseFontFamily(readPreference(FONT_FAMILY_KEY));
}

function parseHiddenNavItems(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return [...new Set(value.filter((item): item is string => typeof item === "string"))];
}

function initialHiddenNavItems(): string[] {
  const value = readPreference(HIDDEN_NAV_ITEMS_KEY);
  if (!value) return [];
  try {
    return parseHiddenNavItems(JSON.parse(value));
  } catch {
    return [];
  }
}

type PreferencesContextValue = {
  language: Language;
  theme: Theme;
  fontFamily: FontFamily;
  hiddenNavItems: string[];
  /** 解析后的实际主题（system 已展开），供需要具体主题名的组件使用。 */
  resolvedTheme: ResolvedTheme;
  /** 当前主题是不是深色系（dark / midnight）；编辑器等只能二选一的地方用它。 */
  isDark: boolean;
  /** 偏好是否已经落到服务端（没登录或服务端不可用时为 false）。 */
  synced: boolean;
  t: Translate;
  setLanguage: (language: Language) => void;
  setTheme: (theme: Theme) => void;
  setFontFamily: (fontFamily: FontFamily) => void;
  setHiddenNavItems: (items: string[]) => void;
};

const PreferencesContext = createContext<PreferencesContextValue | null>(null);

/** 解析后的具体主题：`system` 已经展开成 light / dark。 */
export type ResolvedTheme = Exclude<Theme, "system" | PaletteTheme>;

function resolveTheme(theme: Theme): ResolvedTheme {
  const mode = paletteParts(theme)?.mode ?? theme;
  if (mode !== "system") return mode as ResolvedTheme;
  return typeof window !== "undefined" && window.matchMedia(SYSTEM_THEME).matches ? "dark" : "light";
}

const LIGHT_THEMES = new Set<ResolvedTheme>([
  "light",
  "warm",
  "solarized-light",
  "catppuccin-latte",
  "sakura",
  "paper",
  "colorblind-safe",
  "emerald",
]);

export function PreferencesProvider({children}: {children: ReactNode}) {
  const [language, setLanguageState] = useState(initialLanguage);
  const [theme, setThemeState] = useState(initialTheme);
  const [fontFamily, setFontFamilyState] = useState(initialFontFamily);
  const [hiddenNavItems, setHiddenNavItemsState] = useState(initialHiddenNavItems);
  const [resolvedTheme, setResolvedTheme] = useState<ResolvedTheme>(() => resolveTheme(initialTheme()));
  const [synced, setSynced] = useState(false);
  // 有没有登录决定偏好能不能落到服务端；登录状态变了要重新同步一次。
  const token = useAuth((state) => state.token);

  /**
   * 把偏好写回服务端。
   * 失败时静默降级：本地偏好仍然生效，不该因为服务端不可用就打断使用。
   */
  const persist = useCallback(
    async (preferences: Record<string, unknown>) => {
      if (!token) return;
      try {
        await api.savePreferences(preferences);
        setSynced(true);
      } catch {
        /* 服务端不可用：保留本地偏好 */
      }
    },
    [token],
  );

  const setLanguage = useCallback(
    (next: Language) => {
      setLanguageState(next);
      void persist({[REMOTE_LANGUAGE]: next});
    },
    [persist],
  );

  const setTheme = useCallback(
    (next: Theme) => {
      setThemeState(next);
      void persist({[REMOTE_THEME]: next});
    },
    [persist],
  );

  const setFontFamily = useCallback(
    (next: FontFamily) => {
      setFontFamilyState(next);
      void persist({[REMOTE_FONT_FAMILY]: next});
    },
    [persist],
  );

  const setHiddenNavItems = useCallback(
    (items: string[]) => {
      const next = parseHiddenNavItems(items);
      setHiddenNavItemsState(next);
      void persist({[REMOTE_HIDDEN_NAV_ITEMS]: next});
    },
    [persist],
  );

  useLayoutEffect(() => {
    document.documentElement.lang = language;
    setTranslator(language);
  }, [language]);

  useLayoutEffect(() => {
    const media = window.matchMedia(SYSTEM_THEME);
    const palette = paletteParts(theme);
    const style = document.documentElement.style;
    let keys: string[] = [];
    const apply = () => {
      const next = resolveTheme(theme);
      if (palette) {
        const tokens = paletteTokens(palette.color, next === "dark");
        keys = Object.keys(tokens);
        for (const [key, value] of Object.entries(tokens)) style.setProperty(key, value);
      }
      document.documentElement.dataset.theme = next;
      // data-theme 是具体主题名，data-scheme 只区分明暗两系：
      // 组件样式里「深色下要换一套颜色」的地方认后者，加新深色主题时不用改一遍选择器。
      document.documentElement.dataset.scheme = LIGHT_THEMES.has(next) ? "light" : "dark";
      setResolvedTheme(next);
    };
    apply();
    if ((palette?.mode ?? theme) === "system") media.addEventListener("change", apply);
    return () => {
      media.removeEventListener("change", apply);
      for (const key of keys) style.removeProperty(key);
    };
  }, [theme]);

  useLayoutEffect(() => {
    document.documentElement.dataset.font = fontFamily;
  }, [fontFamily]);

  useEffect(() => savePreference(LANGUAGE_KEY, language), [language]);
  useEffect(() => savePreference(THEME_KEY, theme), [theme]);
  useEffect(() => savePreference(FONT_FAMILY_KEY, fontFamily), [fontFamily]);
  useEffect(() => savePreference(HIDDEN_NAV_ITEMS_KEY, JSON.stringify(hiddenNavItems)), [hiddenNavItems]);

  // 登录后从服务端拉一次偏好：服务端那份才是「跨设备」的那一份。
  // 直接写 state 而不是走 setLanguage，避免把刚拉下来的值又 PUT 回服务端。
  useEffect(() => {
    if (!token) {
      setSynced(false);
      return;
    }
    let stale = false;
    api
      .preferences()
      .then((data) => {
        if (stale) return;
        const remote = data.preferences ?? {};
        const nextLanguage = remote[REMOTE_LANGUAGE];
        const nextTheme = parseTheme(remote[REMOTE_THEME]);
        const nextFontFamily = remote[REMOTE_FONT_FAMILY];
        const nextHiddenNavItems = remote[REMOTE_HIDDEN_NAV_ITEMS];
        if (nextLanguage === "en" || nextLanguage === "zh-CN") setLanguageState(nextLanguage);
        if (nextTheme) setThemeState(nextTheme);
        if (nextFontFamily === "system" || nextFontFamily === "inter" || nextFontFamily === "noto-sans-sc") {
          setFontFamilyState(parseFontFamily(nextFontFamily));
        }
        if (Array.isArray(nextHiddenNavItems))
          setHiddenNavItemsState(parseHiddenNavItems(nextHiddenNavItems));
        setSynced(true);
      })
      .catch(() => {
        /* 拉不到就用本地那份 */
      });
    return () => {
      stale = true;
    };
  }, [token]);

  // context value 必须是稳定引用：它是内联对象，provider 每重渲染一次就会生成
  // 一个新 value，从而让**所有**消费者无条件重渲染——`React.memo` 拦不住 context。
  // 偏好本身很少变（切语言/主题/字体），所以这里按依赖项缓存，让下游的 memo 生效。
  const value = useMemo<PreferencesContextValue>(
    () => ({
      language,
      theme,
      fontFamily,
      hiddenNavItems,
      resolvedTheme,
      isDark: !LIGHT_THEMES.has(resolvedTheme),
      synced,
      t: translatorFor(language),
      setLanguage,
      setTheme,
      setFontFamily,
      setHiddenNavItems,
    }),
    [
      language,
      theme,
      fontFamily,
      hiddenNavItems,
      resolvedTheme,
      synced,
      setLanguage,
      setTheme,
      setFontFamily,
      setHiddenNavItems,
    ],
  );

  return <PreferencesContext.Provider value={value}>{children}</PreferencesContext.Provider>;
}

export function usePreferences() {
  const value = useContext(PreferencesContext);
  if (!value) throw new Error("PreferencesProvider is required");
  return value;
}
