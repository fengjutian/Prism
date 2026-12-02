import {english} from "./english";

export type Language = "zh-CN" | "en";
export type Theme = "light" | "dark" | "system";
export type Translate = (text: string, ...values: unknown[]) => string;

/**
 * 翻译函数与当前语言。
 *
 * **为什么单独一个模块。** `tr` 是给 store、事件回调等**非 React 代码**用的
 * 当前翻译函数，它随语言切换更新。原先它住在 `preferences/Preferences.tsx`，
 * 于是 `stores/chat.ts` 为了拿 `tr` 把整个 Provider 拉进依赖图——而 Provider
 * 又依赖 auth store 与 api 模块。store 的单元测试会把 `../api` 整个 mock 掉，
 * 于是「为了一个翻译函数」连带出一串 mock 缺失。
 *
 * 把「翻译」与「偏好 Provider」拆开之后，翻译这一层没有任何运行时依赖，
 * Provider 的远端同步依赖也不会外溢到 store 上。
 */
function translator(language: Language): Translate {
  return (text,...values)=>{
    const message=language==="en" ? english.get(text) ?? text : text;
    return values.length ? message.replace(/\{(\d+)\}/g,(_,index)=>String(values[Number(index)])) : message;
  };
}

const translators = {"zh-CN":translator("zh-CN"), en:translator("en")};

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
