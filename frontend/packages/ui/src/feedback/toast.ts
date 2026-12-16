import type {ReactNode} from "react";

export type ToastKind = "success" | "info" | "warning" | "error";
export type ToastOptions = {description: ReactNode; title?: ReactNode; type?: ToastKind; timeout?: number};
export type ToastHandler = (options: ToastOptions) => void;
let handler: ToastHandler | null = null;
export function setToastHandler(next: ToastHandler | null) {
  handler = next;
}
const show = (
  type: ToastKind,
  description: ReactNode,
  options?: Omit<ToastOptions, "type" | "description">,
) => handler?.({type, description, ...options});
export const toast = {
  show: (options: ToastOptions) => handler?.(options),
  success: (content: ReactNode) => show("success", content),
  info: (content: ReactNode) => show("info", content),
  warning: (content: ReactNode) => show("warning", content),
  error: (content: ReactNode) => show("error", content),
};

export type NotificationOptions = ToastOptions & {
  placement?: "top-right" | "top-left" | "bottom-right" | "bottom-left";
};
export const notification = {
  open: (options: NotificationOptions) => handler?.(options),
  success: (options: Omit<NotificationOptions, "type">) => handler?.({...options, type: "success"}),
  info: (options: Omit<NotificationOptions, "type">) => handler?.({...options, type: "info"}),
  warning: (options: Omit<NotificationOptions, "type">) => handler?.({...options, type: "warning"}),
  error: (options: Omit<NotificationOptions, "type">) => handler?.({...options, type: "error"}),
};
