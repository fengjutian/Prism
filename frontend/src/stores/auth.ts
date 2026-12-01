import {create} from "zustand";
import {api, keyStore} from "../api";
import type {Me} from "../types";

/** ApiError 带 status；这里只关心状态码，不要求必须是 Error 实例。 */
function statusOf(error: unknown): number | undefined {
  return typeof error === "object" && error !== null && "status" in error
    ? (error as {status?: number}).status
    : undefined;
}

interface AuthState {
  apiKey: string;
  me: Me | null;
  /** 最近一次登录是否因密钥无效被拒绝。 */
  rejected: boolean;
  loadingMe: boolean;
  signIn: (key: string) => Promise<boolean>;
  loadMe: () => Promise<void>;
  signOut: () => void;
  /** 401 时清空本地身份并回到登录页。 */
  expire: () => void;
}

export const useAuth = create<AuthState>((set, get) => ({
  apiKey: keyStore.get(),
  me: null,
  rejected: false,
  loadingMe: false,
  signIn: async (key) => {
    const trimmed = key.trim();
    if (!trimmed) return false;
    keyStore.set(trimmed);
    set({apiKey: trimmed, rejected: false, loadingMe: true});
    try {
      const me = await api.me();
      set({me, loadingMe: false});
      return true;
    } catch (error) {
      keyStore.set("");
      set({apiKey: "", me: null, rejected: true, loadingMe: false});
      if (statusOf(error) !== 401) throw error;
      return false;
    }
  },
  loadMe: async () => {
    if (!get().apiKey) return;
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
    keyStore.set("");
    set({apiKey: "", me: null, rejected: false});
  },
  expire: () => {
    keyStore.set("");
    set({apiKey: "", me: null, rejected: true});
  },
}));
