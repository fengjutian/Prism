import {AlertDialog as BaseAlertDialog} from "@base-ui/react/alert-dialog";
import {Toast as BaseToast} from "@base-ui/react/toast";
import {Check, Info, TriangleAlert, X} from "lucide-react";
import {useContext, useEffect, useMemo, useState} from "react";
import type {ReactNode} from "react";
import {Button} from "../form/button";
import {ToastContext} from "../internal/toast";
import type {MessageApi} from "../internal/toast";
import {setToastHandler} from "./toast";
import {useUiLocale} from "../internal/locale";
import {setConfirmHandler} from "../overlay/confirm";
import type {ConfirmRequest} from "../overlay/confirm";

const toastManager = BaseToast.createToastManager();

function ToastViewport() {
  const {toasts} = BaseToast.useToastManager();
  return (
    <BaseToast.Portal>
      <BaseToast.Viewport className="ui-toasts">
        {toasts.map((toast) => (
          <BaseToast.Root
            key={toast.id}
            toast={toast}
            className={`ui-toast ui-toast-${toast.type ?? "info"}`}
          >
            <BaseToast.Content>
              {toast.type === "success" ? (
                <Check size={16} />
              ) : toast.type === "error" ? (
                <X size={16} />
              ) : toast.type === "warning" ? (
                <TriangleAlert size={16} />
              ) : (
                <Info size={16} />
              )}
              <span className="ui-toast-copy">
                {toast.title && <BaseToast.Title>{toast.title}</BaseToast.Title>}
                <BaseToast.Description>{toast.description}</BaseToast.Description>
              </span>
            </BaseToast.Content>
          </BaseToast.Root>
        ))}
      </BaseToast.Viewport>
    </BaseToast.Portal>
  );
}

export function UIApp({children}: {children: ReactNode}) {
  const locale = useUiLocale();
  const [confirmRequest, setConfirmRequest] = useState<ConfirmRequest | null>(null);
  useEffect(() => {
    setConfirmHandler(setConfirmRequest);
    setToastHandler((options) =>
      toastManager.add({
        type: options.type ?? "info",
        title: options.title,
        description: options.description,
        timeout: options.timeout,
        priority: options.type === "error" ? "high" : undefined,
      }),
    );
    return () => {
      setConfirmHandler(null);
      setToastHandler(null);
    };
  }, []);
  const settleConfirm = (ok: boolean) => {
    confirmRequest?.resolve(ok);
    setConfirmRequest(null);
  };
  const api = useMemo<MessageApi>(
    () => ({
      success: (content) => toastManager.add({type: "success", description: content}),
      info: (content) => toastManager.add({type: "info", description: content}),
      warning: (content) => toastManager.add({type: "warning", description: content}),
      error: (content) => toastManager.add({type: "error", description: content, priority: "high"}),
    }),
    [],
  );
  return (
    <ToastContext.Provider value={api}>
      <BaseToast.Provider toastManager={toastManager} timeout={3200}>
        {children}
        <ToastViewport />
      </BaseToast.Provider>
      <BaseAlertDialog.Root
        open={confirmRequest !== null}
        onOpenChange={(open) => {
          if (!open) settleConfirm(false);
        }}
      >
        <BaseAlertDialog.Portal>
          <BaseAlertDialog.Backdrop className="ui-modal-backdrop" />
          <BaseAlertDialog.Popup className="ui-modal" style={{width: 460}}>
            <header className="ui-modal-head">
              <BaseAlertDialog.Title className="ui-modal-title">
                {confirmRequest?.title}
              </BaseAlertDialog.Title>
            </header>
            <BaseAlertDialog.Description className="ui-modal-body">
              {confirmRequest?.description}
            </BaseAlertDialog.Description>
            <div className="ui-modal-foot">
              <Button onClick={() => settleConfirm(false)}>
                {confirmRequest?.cancelText ?? locale.cancel}
              </Button>
              <Button type="primary" danger={confirmRequest?.danger} onClick={() => settleConfirm(true)}>
                {confirmRequest?.okText ?? locale.confirm}
              </Button>
            </div>
          </BaseAlertDialog.Popup>
        </BaseAlertDialog.Portal>
      </BaseAlertDialog.Root>
    </ToastContext.Provider>
  );
}

function useAppMessage() {
  return {message: useContext(ToastContext)};
}
export const App = Object.assign(UIApp, {useApp: useAppMessage});
