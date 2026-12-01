import {create} from "zustand";
import {ApiError} from "../api";

interface UiState {
  error: string;
  notice: string;
  /** 由 App 注册：401 时清空身份，避免 store 之间互相 import。 */
  onUnauthorized: (() => void) | null;
  setUnauthorizedHandler: (handler: (() => void) | null) => void;
  setError: (message: string) => void;
  setNotice: (message: string) => void;
  clearError: () => void;
  clearNotice: () => void;
  /** 统一错误入口：401 交给认证层处理，其余落到提示条。 */
  handle: (error: unknown) => void;
}

export const useUi = create<UiState>((set, get) => ({
  error: "",
  notice: "",
  onUnauthorized: null,
  setUnauthorizedHandler: (handler) => set({onUnauthorized: handler}),
  setError: (message) => set({error: message}),
  setNotice: (message) => set({notice: message}),
  clearError: () => set({error: ""}),
  clearNotice: () => set({notice: ""}),
  handle: (error) => {
    if (error instanceof ApiError && error.status === 401) {
      get().onUnauthorized?.();
      return;
    }
    set({error: error instanceof Error ? error.message : String(error)});
  },
}));
