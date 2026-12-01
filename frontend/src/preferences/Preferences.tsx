import {createContext,useContext,useEffect,useLayoutEffect,useState} from "react";
import type {ReactNode} from "react";
import {english} from "./english";

type Language = "zh-CN" | "en";
type Theme = "light" | "dark" | "system";
type Translate = (text: string, ...values: unknown[]) => string;
const LANGUAGE_KEY = "agent-platform.language";
const THEME_KEY = "agent-platform.theme";
const SYSTEM_THEME = "(prefers-color-scheme: dark)";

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
const PreferencesContext = createContext<{
  language: Language;
  theme: Theme;
  t: Translate;
  setLanguage: (language: Language) => void;
  setTheme: (theme: Theme) => void;
} | null>(null);

export function PreferencesProvider({children}:{children:ReactNode}) {
  const [language,setLanguage]=useState(initialLanguage);
  const [theme,setTheme]=useState(initialTheme);

  useLayoutEffect(()=>{
    document.documentElement.lang=language;
  },[language]);

  useLayoutEffect(()=>{
    const media=window.matchMedia(SYSTEM_THEME);
    const apply=()=>{
      document.documentElement.dataset.theme=theme==="system" ? (media.matches?"dark":"light") : theme;
    };
    apply();
    if(theme!=="system") return;
    media.addEventListener("change",apply);
    return ()=>media.removeEventListener("change",apply);
  },[theme]);

  useEffect(()=>savePreference(LANGUAGE_KEY,language),[language]);
  useEffect(()=>savePreference(THEME_KEY,theme),[theme]);

  return <PreferencesContext.Provider value={{language,theme,t:translators[language],setLanguage,setTheme}}>
    {children}
  </PreferencesContext.Provider>;
}

export function usePreferences() {
  const value=useContext(PreferencesContext);
  if(!value) throw new Error("PreferencesProvider is required");
  return value;
}
