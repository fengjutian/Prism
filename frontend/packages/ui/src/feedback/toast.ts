import {Toast as BaseToast} from "@base-ui/react/toast";
import {createElement, type ReactNode} from "react";

export const toastManager = BaseToast.createToastManager();

export type ToastKind = "success" | "info" | "warning" | "error";
export type ToastOptions = {description: ReactNode; title?: ReactNode; type?: ToastKind; timeout?: number};
const renderDescription = ({title, description}: ToastOptions) =>
  title == null
    ? description
    : createElement(
        "span",
        {className: "ui-toast-copy"},
        createElement("strong", null, title),
        createElement("span", null, description),
      );
const add = (options: ToastOptions) =>
  toastManager.add({
    type: options.type ?? "info",
    description: renderDescription(options),
    timeout: options.timeout,
    priority: options.type === "error" ? "high" : undefined,
  });
const show = (
  type: ToastKind,
  description: ReactNode,
  options?: Omit<ToastOptions, "type" | "description">,
) => add({type, description, ...options});
export const toast = {
  show: add,
  success: (content: ReactNode) => show("success", content),
  info: (content: ReactNode) => show("info", content),
  warning: (content: ReactNode) => show("warning", content),
  error: (content: ReactNode) => show("error", content),
};

export type NotificationOptions = ToastOptions & {
  placement?: "top-right" | "top-left" | "bottom-right" | "bottom-left";
};
export const notification = {
  open: add,
  success: (options: Omit<NotificationOptions, "type">) => add({...options, type: "success"}),
  info: (options: Omit<NotificationOptions, "type">) => add({...options, type: "info"}),
  warning: (options: Omit<NotificationOptions, "type">) => add({...options, type: "warning"}),
  error: (options: Omit<NotificationOptions, "type">) => add({...options, type: "error"}),
};
