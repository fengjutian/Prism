import {create} from "zustand";
import {api, readCsrfToken, tokenStore} from "../../api";
import type {Me} from "../../types";

/**
 * cookie 会话模式的标记。
 *
 * 服务端开了 cookie 会话（`COOKIE_SESSION_ENABLED`）时，登录响应会种下
 * `csrf_token` cookie——**它不是 HttpOnly**，前端读得到，这就是「服务端开了
 * cookie 会话」的信号。
 *
 * 此时**不把 access token 存进 sessionStorage**：那正是这套机制要消掉的
 * XSS 窃取面（cookie 是 HttpOnly，JS 读不到）。
 * 状态里的 `token` 只是一个「已登录」标记，用这个常量占位。
 */
export const COOKIE_SESSION_MARKER = "cookie-session";

/** 当前是不是 cookie 会话模式（服务端种下了 csrf cookie）。 */
export function cookieSessionActive(): boolean {
  return readCsrfToken() !== "";
}

/** ApiError 带 status；这里只关心状态码，不要求必须是 Error 实例。 */
function statusOf(error: unknown): number | undefined {
  return typeof error === "object" && error !== null && "status" in error
    ? (error as {status?: number}).status
    : undefined;
}

interface AuthState {
  /** OIDC 签发的 access token，仅存在当前标签页。 */
  token: string;
  me: Me | null;
  /** 最近一次登录是否因 token 失效被拒绝。 */
  rejected: boolean;
  loadingMe: boolean;
  /** 用 IdP 回调换到的 access token 建立会话。 */
  signInWithToken: (token: string) => Promise<boolean>;
  loadMe: () => Promise<void>;
  signOut: () => void;
  /** 401 时清空本地身份并回到登录页。 */
  expire: () => void;
}

export const useAuth = create<AuthState>((set, get) => ({
  // cookie 会话模式下 sessionStorage 里没有 token，但 cookie 还在——刷新后仍算已登录。
  token: tokenStore.get() || (cookieSessionActive() ? COOKIE_SESSION_MARKER : ""),
  me: null,
  rejected: false,
  loadingMe: false,
  signInWithToken: async (token) => {
    const trimmed = token.trim();
    if (!trimmed) return false;
    // cookie 会话模式：服务端已经种下 HttpOnly 会话 cookie，
    // 不要再把 token 存进 sessionStorage（那会让 XSS 又能偷到它）。
    const cookieMode = cookieSessionActive();
    if (!cookieMode) tokenStore.set(trimmed);
    set({token: cookieMode ? COOKIE_SESSION_MARKER : trimmed, rejected: false, loadingMe: true});
    try {
      const me = await api.me();
      set({me, loadingMe: false});
      return true;
    } catch (error) {
      set({loadingMe: false});
      if (statusOf(error) === 401) {
        tokenStore.set("");
        set({token: "", me: null, rejected: true});
        return false;
      }
      throw error;
    }
  },
  loadMe: async () => {
    if (!get().token) return;
    set({loadingMe: true});
    try {
      set({me: await api.me(), loadingMe: false});
    } catch (error) {
      if (statusOf(error) === 401) {
        get().expire();
        return;
      }
      set({loadingMe: false});
      throw error;
    }
  },
  signOut: () => {
    void api.passwordLogout().catch(() => {
      /* 会话已失效也无所谓 */
    });
    tokenStore.set("");
    set({token: "", me: null, rejected: false});
  },
  expire: () => {
    tokenStore.set("");
    set({token: "", me: null, rejected: true});
  },
}));
