import {create} from "zustand";
import {ApiError} from "../api";

/**
 * 错误分类：`network` 表示请求根本没到达服务端（ApiError.status === 0）。
 * 提示条据此给出「服务器设置」入口，而不是只留一句无法行动的报错。
 * 被主动取消（切页/超时）的请求不算故障，不弹提示条。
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

const NOTICE_DURATION_MS = 4000;
const ERROR_DURATION_MS = 6000;
let errorTimer: ReturnType<typeof setTimeout> | undefined;
let noticeTimer: ReturnType<typeof setTimeout> | undefined;

export const useUi = create<UiState>((set, get) => ({
  error: "",
  errorKind: "",
  notice: "",
  onUnauthorized: null,
  setUnauthorizedHandler: (handler) => set({onUnauthorized: handler}),
  setError: (message) => {
    clearTimeout(errorTimer);
    errorTimer = message ? setTimeout(get().clearError, ERROR_DURATION_MS) : undefined;
    set({error: message, errorKind: message ? "other" : ""});
  },
  setNotice: (message) => {
    clearTimeout(noticeTimer);
    noticeTimer = message ? setTimeout(get().clearNotice, NOTICE_DURATION_MS) : undefined;
    set({notice: message});
  },
  clearError: () => get().setError(""),
  clearNotice: () => get().setNotice(""),
  handle: (error) => {
    if (error instanceof ApiError && error.status === 401) {
      get().onUnauthorized?.();
      return;
    }
    // 取消是正常路径（组件卸载、切换页面、流式回复被中断），不是需要用户处理的失败。
    if (error instanceof ApiError && error.failure === "aborted") return;
    if (error instanceof ApiError && error.status === 0) {
      clearTimeout(errorTimer);
      set({error: error.message, errorKind: "network"});
      return;
    }
    get().setError(error instanceof Error ? error.message : String(error));
  },
}));
