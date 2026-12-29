import {Toast as BaseToast} from "@base-ui/react/toast";
import {createElement, type ReactNode} from "react";

export const toastManager = BaseToast.createToastManager();

export type ToastKind = "success" | "info" | "warning" | "error";
export type ToastPlacement = "top-right" | "top-left" | "bottom-right" | "bottom-left";
export type ToastOptions = {
  id?: string;
  description: ReactNode;
  title?: ReactNode;
  type?: ToastKind;
  timeout?: number;
  placement?: ToastPlacement;
};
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
    id: options.id,
    type: options.type ?? "info",
    description: renderDescription(options),
    timeout: options.timeout,
    priority: options.type === "error" ? "high" : undefined,
    data: {placement: options.placement ?? "bottom-right"},
  });
const show = (
  type: ToastKind,
  description: ReactNode,
  options?: Omit<ToastOptions, "type" | "description">,
) =>
  add({
    type,
    description,
    // Reusing a live toast ID restarts its timer without adding another card.
    id: typeof description === "string" ? `message:${type}:${description}` : undefined,
    ...options,
  });
export const toast = {
  show: add,
  success: (content: ReactNode) => show("success", content),
  info: (content: ReactNode) => show("info", content),
  warning: (content: ReactNode) => show("warning", content),
  error: (content: ReactNode) => show("error", content),
  close: (id?: string) => toastManager.close(id),
  update: (id: string, options: Partial<ToastOptions>) =>
    toastManager.update(id, {
      type: options.type,
      description: options.description == null ? undefined : renderDescription(options as ToastOptions),
      timeout: options.timeout,
      data: options.placement ? {placement: options.placement} : undefined,
    }),
  promise: <T>(
    promise: Promise<T>,
    options: {
      loading: ReactNode;
      success: ReactNode | ((value: T) => ReactNode);
      error: ReactNode | ((error: unknown) => ReactNode);
    },
  ) =>
    toastManager.promise(promise, {
      loading: {description: options.loading},
      success: (value) => ({
        type: "success",
        description: typeof options.success === "function" ? options.success(value) : options.success,
      }),
      error: (error) => ({
        type: "error",
        description: typeof options.error === "function" ? options.error(error) : options.error,
      }),
    }),
};

export type NotificationOptions = ToastOptions;
export const notification = {
  open: add,
  success: (options: Omit<NotificationOptions, "type">) => add({...options, type: "success"}),
  info: (options: Omit<NotificationOptions, "type">) => add({...options, type: "info"}),
  warning: (options: Omit<NotificationOptions, "type">) => add({...options, type: "warning"}),
  error: (options: Omit<NotificationOptions, "type">) => add({...options, type: "error"}),
  close: toast.close,
  update: toast.update,
};
