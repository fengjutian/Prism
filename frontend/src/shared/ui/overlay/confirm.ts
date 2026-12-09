import type {ReactNode} from "react";

export type ConfirmOptions = {
  title: ReactNode;
  description?: ReactNode;
  okText?: ReactNode;
  cancelText?: ReactNode;
  /** 确认按钮用危险色（删除类操作）。 */
  danger?: boolean;
};

export type ConfirmRequest = ConfirmOptions & {resolve: (ok: boolean) => void};

let confirmBridge: ((request: ConfirmRequest) => void) | null = null;

/** 由 `<UIApp>` 挂载时注册；传 null 表示卸载。 */
export function setConfirmHandler(handler: ((request: ConfirmRequest) => void) | null) {
  confirmBridge = handler;
}

/**
 * 命令式确认框，替代 `window.confirm`：跟随主题、可 i18n、支持危险色。
 *
 * 需要外层有 `<App>`（`UIApp`）提供宿主；未挂载时退化为原生 `window.confirm`，
 * 这样单测或独立渲染的组件也不会炸。
 *
 * ```ts
 * if (!(await confirmDialog({title: t("确定删除？"), danger: true}))) return;
 * ```
 */
export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
  return new Promise((resolve) => {
    if (!confirmBridge) {
      resolve(window.confirm(typeof options.title === "string" ? options.title : ""));
      return;
    }
    confirmBridge({...options, resolve});
  });
}
