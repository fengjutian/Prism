import {AlertDialog as BaseAlertDialog} from "@base-ui/react/alert-dialog";
import {Toast as BaseToast} from "@base-ui/react/toast";
import {Check, Info, TriangleAlert, X} from "lucide-react";
import {useContext, useEffect, useState} from "react";
import type {ReactNode} from "react";
import {Button} from "../form/button";
import {ToastContext} from "../internal/toast";
import {toast, toastManager} from "./toast";
import {useUiLocale} from "../internal/locale";
import {setConfirmHandler} from "../overlay/confirm";
import type {ConfirmRequest} from "../overlay/confirm";

function ToastViewport() {
  const {toasts} = BaseToast.useToastManager();
  return (
    <BaseToast.Portal>
      <BaseToast.Viewport className="ui-toasts">
        {(["bottom-right", "bottom-left", "top-right", "top-left"] as const).map((placement) => {
          const items = toasts.filter((item) => (item.data?.placement ?? "bottom-right") === placement);
          if (!items.length) return null;
          return (
            <div className={`ui-toast-stack ui-toast-${placement}`} key={placement}>
              {items.map((toast) => (
                <BaseToast.Root
                  key={toast.id}
                  toast={toast}
                  className={`ui-toast ui-toast-${toast.type ?? "info"}`}
                >
                  <BaseToast.Content className="ui-toast-content">
                    <span className="ui-toast-icon" aria-hidden="true">
                      {toast.type === "success" ? (
                        <Check size={16} />
                      ) : toast.type === "error" ? (
                        <X size={16} />
                      ) : toast.type === "warning" ? (
                        <TriangleAlert size={16} />
                      ) : (
                        <Info size={16} />
                      )}
                    </span>
                    <BaseToast.Description className="ui-toast-description">
                      {toast.description}
                    </BaseToast.Description>
                  </BaseToast.Content>
                </BaseToast.Root>
              ))}
            </div>
          );
        })}
      </BaseToast.Viewport>
    </BaseToast.Portal>
  );
}

export function UIApp({children}: {children: ReactNode}) {
  const locale = useUiLocale();
  const [confirmRequest, setConfirmRequest] = useState<ConfirmRequest | null>(null);
  useEffect(() => {
    setConfirmHandler(setConfirmRequest);
    return () => setConfirmHandler(null);
  }, []);
  const settleConfirm = (ok: boolean) => {
    confirmRequest?.resolve(ok);
    setConfirmRequest(null);
  };
  return (
    <ToastContext.Provider value={toast}>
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
