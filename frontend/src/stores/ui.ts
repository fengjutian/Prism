import {create} from "zustand";
import {ApiError} from "../api";

/**
 * 错误分类：`network` 表示请求根本没到达服务端（ApiError.status === 0）。
 * 提示条据此给出「服务器设置」入口，而不是只留一句无法行动的报错。
 */
export type UiErrorKind = "" | "network" | "other";

interface UiState {
  error: string;
  errorKind: UiErrorKind;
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
  errorKind: "",
  notice: "",
  onUnauthorized: null,
  setUnauthorizedHandler: (handler) => set({onUnauthorized: handler}),
  setError: (message) => set({error: message, errorKind: "other"}),
  setNotice: (message) => set({notice: message}),
  clearError: () => set({error: "", errorKind: ""}),
  clearNotice: () => set({notice: ""}),
  handle: (error) => {
    if (error instanceof ApiError && error.status === 401) {
      get().onUnauthorized?.();
      return;
    }
    set({
      error: error instanceof Error ? error.message : String(error),
      errorKind: error instanceof ApiError && error.status === 0 ? "network" : "other",
    });
  },
}));
