import {createContext} from "react";
import type {ReactNode} from "react";

/** Toast 队列项（由 `UIApp` 维护）。 */
export type Toast = {id: number; type: "success" | "info" | "warning" | "error"; content: ReactNode};

/** `App.useApp().message` 的命令式 API。 */
export type MessageApi = {
  success: (content: ReactNode) => void;
  info: (content: ReactNode) => void;
  warning: (content: ReactNode) => void;
  error: (content: ReactNode) => void;
};

/** 在没有 `<App>` 时退化为空实现，避免调用方判空。 */
export const ToastContext = createContext<MessageApi>({
  success: () => {},
  info: () => {},
  warning: () => {},
  error: () => {},
});
