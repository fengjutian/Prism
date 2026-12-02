import {createContext,useCallback,useContext,useEffect,useLayoutEffect,useState} from "react";
import type {ReactNode} from "react";
import {api} from "../api";
import {useAuth} from "../stores/auth";
import {english} from "./english";

type Language = "zh-CN" | "en";
type Theme = "light" | "dark" | "system";
type Translate = (text: string, ...values: unknown[]) => string;
const LANGUAGE_KEY = "agent-platform.language";
const THEME_KEY = "agent-platform.theme";
const SYSTEM_THEME = "(prefers-color-scheme: dark)";
/** 服务端偏好表里的键名：按身份存，键名限长 120。 */
const REMOTE_LANGUAGE = "language";
const REMOTE_THEME = "theme";

function readPreference(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}

function savePreference(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* Session preferences still work. */ }
}

function initialLanguage(): Language {
  return readPreference(LANGUAGE_KEY)==="en" ? "en" : "zh-CN";
}

function initialTheme(): Theme {
  const theme=readPreference(THEME_KEY);
  return theme==="light" || theme==="dark" ? theme : "system";
}

function translator(language: Language): Translate {
  return (text,...values)=>{
    const message=language==="en" ? english.get(text) ?? text : text;
    return values.length ? message.replace(/\{(\d+)\}/g,(_,index)=>String(values[Number(index)])) : message;
  };
}

const translators = {"zh-CN":translator("zh-CN"), en:translator("en")};

/** 供 store、事件回调等非 React 代码使用的当前翻译函数（随语言切换更新）。 */
export let tr: Translate = translators["zh-CN"];
const PreferencesContext = createContext<{
  language: Language;
  theme: Theme;
  /** 解析后的实际主题，供 antd 等需要具体明暗值的库使用。 */
  resolvedTheme: "light" | "dark";
  /** 偏好是否已经落到服务端（没登录或服务端不可用时为 false）。 */
  synced: boolean;
  t: Translate;
  setLanguage: (language: Language) => void;
  setTheme: (theme: Theme) => void;
} | null>(null);

function resolveTheme(theme: Theme): "light" | "dark" {
  if(theme!=="system") return theme;
  return typeof window!=="undefined" && window.matchMedia(SYSTEM_THEME).matches ? "dark" : "light";
}

export function PreferencesProvider({children}:{children:ReactNode}) {
  const [language,setLanguageState]=useState(initialLanguage);
  const [theme,setThemeState]=useState(initialTheme);
  const [resolvedTheme,setResolvedTheme]=useState(()=>resolveTheme(initialTheme()));
  const [synced,setSynced]=useState(false);
  // 有没有登录决定偏好能不能落到服务端；登录状态变了要重新同步一次。
  const apiKey=useAuth((state)=>state.apiKey);

  /**
   * 把偏好写回服务端。
   * 失败时静默降级：本地偏好仍然生效，不该因为服务端不可用就打断使用。
   */
  const persist=useCallback(async (preferences:Record<string,unknown>)=>{
    if(!apiKey) return;
    try { await api.savePreferences(preferences); setSynced(true); }
    catch { /* 服务端不可用：保留本地偏好 */ }
  },[apiKey]);

  const setLanguage=useCallback((next:Language)=>{
    setLanguageState(next);
    void persist({[REMOTE_LANGUAGE]:next});
  },[persist]);

  const setTheme=useCallback((next:Theme)=>{
    setThemeState(next);
    void persist({[REMOTE_THEME]:next});
  },[persist]);

  useLayoutEffect(()=>{
    document.documentElement.lang=language;
    tr=translators[language];
  },[language]);

  useLayoutEffect(()=>{
    const media=window.matchMedia(SYSTEM_THEME);
    const apply=()=>{
      const next=theme==="system" ? (media.matches?"dark":"light") : theme;
      document.documentElement.dataset.theme=next;
      setResolvedTheme(next);
    };
    apply();
    if(theme!=="system") return;
    media.addEventListener("change",apply);
    return ()=>media.removeEventListener("change",apply);
  },[theme]);

  useEffect(()=>savePreference(LANGUAGE_KEY,language),[language]);
  useEffect(()=>savePreference(THEME_KEY,theme),[theme]);

  // 登录后从服务端拉一次偏好：服务端那份才是「跨设备」的那一份。
  // 直接写 state 而不是走 setLanguage，避免把刚拉下来的值又 PUT 回服务端。
  useEffect(()=>{
    if(!apiKey) { setSynced(false); return; }
    let stale=false;
    api.preferences().then((data)=>{
      if(stale) return;
      const remote=data.preferences ?? {};
      const nextLanguage=remote[REMOTE_LANGUAGE];
      const nextTheme=remote[REMOTE_THEME];
      if(nextLanguage==="en" || nextLanguage==="zh-CN") setLanguageState(nextLanguage);
      if(nextTheme==="light" || nextTheme==="dark" || nextTheme==="system") setThemeState(nextTheme);
      setSynced(true);
    }).catch(()=>{ /* 拉不到就用本地那份 */ });
    return ()=>{ stale=true; };
  },[apiKey]);

  return <PreferencesContext.Provider value={{language,theme,resolvedTheme,synced,t:translators[language],setLanguage,setTheme}}>
    {children}</PreferencesContext.Provider>;
}

export function usePreferences() {
  const value=useContext(PreferencesContext);
  if(!value) throw new Error("PreferencesProvider is required");
  return value;
}
