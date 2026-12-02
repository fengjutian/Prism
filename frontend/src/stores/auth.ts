import {create} from "zustand";
import {api, tokenStore} from "../api";
import type {Me} from "../types";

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
  token: tokenStore.get(),
  me: null,
  rejected: false,
  loadingMe: false,
  signInWithToken: async (token) => {
    const trimmed = token.trim();
    if (!trimmed) return false;
    // 先落 token，`/me` 请求才能带上它；401 时再清掉。
    tokenStore.set(trimmed);
    set({token: trimmed, rejected: false, loadingMe: true});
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
    void api.passwordLogout().catch(() => { /* 会话已失效也无所谓 */ });
    tokenStore.set("");
    set({token: "", me: null, rejected: false});
  },
  expire: () => {
    tokenStore.set("");
    set({token: "", me: null, rejected: true});
  },
}));
