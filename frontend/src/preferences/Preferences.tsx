import {createContext, useCallback, useContext, useEffect, useLayoutEffect, useState} from "react";
import type {ReactNode} from "react";
import {api} from "../api";
import {useAuth} from "../stores/auth";
import {setTranslator, translatorFor} from "./translator";
import type {FontFamily, Language, Theme, Translate} from "./translator";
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
  const theme = readPreference(THEME_KEY);
  return theme === "light" || theme === "dark" ? theme : "system";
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

const PreferencesContext = createContext<{
  language: Language;
  theme: Theme;
  fontFamily: FontFamily;
  hiddenNavItems: string[];
  /** 解析后的实际主题，供需要具体明暗值的组件使用。 */
  resolvedTheme: "light" | "dark";
  /** 偏好是否已经落到服务端（没登录或服务端不可用时为 false）。 */
  synced: boolean;
  t: Translate;
  setLanguage: (language: Language) => void;
  setTheme: (theme: Theme) => void;
  setFontFamily: (fontFamily: FontFamily) => void;
  setHiddenNavItems: (items: string[]) => void;
} | null>(null);

function resolveTheme(theme: Theme): "light" | "dark" {
  if (theme !== "system") return theme;
  return typeof window !== "undefined" && window.matchMedia(SYSTEM_THEME).matches ? "dark" : "light";
}

export function PreferencesProvider({children}: {children: ReactNode}) {
  const [language, setLanguageState] = useState(initialLanguage);
  const [theme, setThemeState] = useState(initialTheme);
  const [fontFamily, setFontFamilyState] = useState(initialFontFamily);
  const [hiddenNavItems, setHiddenNavItemsState] = useState(initialHiddenNavItems);
  const [resolvedTheme, setResolvedTheme] = useState(() => resolveTheme(initialTheme()));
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
    const apply = () => {
      const next = theme === "system" ? (media.matches ? "dark" : "light") : theme;
      document.documentElement.dataset.theme = next;
      setResolvedTheme(next);
    };
    apply();
    if (theme !== "system") return;
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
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
        const nextTheme = remote[REMOTE_THEME];
        const nextFontFamily = remote[REMOTE_FONT_FAMILY];
        const nextHiddenNavItems = remote[REMOTE_HIDDEN_NAV_ITEMS];
        if (nextLanguage === "en" || nextLanguage === "zh-CN") setLanguageState(nextLanguage);
        if (nextTheme === "light" || nextTheme === "dark" || nextTheme === "system") setThemeState(nextTheme);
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

  return (
    <PreferencesContext.Provider
      value={{
        language,
        theme,
        fontFamily,
        hiddenNavItems,
        resolvedTheme,
        synced,
        t: translatorFor(language),
        setLanguage,
        setTheme,
        setFontFamily,
        setHiddenNavItems,
      }}
    >
      {children}
    </PreferencesContext.Provider>
  );
}

export function usePreferences() {
  const value = useContext(PreferencesContext);
  if (!value) throw new Error("PreferencesProvider is required");
  return value;
}
