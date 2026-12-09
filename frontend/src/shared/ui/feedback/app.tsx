/** 从 kit.tsx 拆出的分组模块：对外仍由 `@ui/kit` 统一导出。 */
import {
  Children,
  cloneElement,
  isValidElement,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type {CSSProperties, ChangeEvent, ComponentProps, ReactElement, ReactNode} from "react";
import {Check, ChevronDown, ChevronLeft, ChevronRight, Inbox, TriangleAlert, X} from "lucide-react";
import {cx} from "../internal/cx";
import type {Size} from "../internal/types";
import {createPortal} from "react-dom";
import {Info} from "lucide-react";
import {Button} from "../form/button";
import {Modal} from "../overlay/modal";
import {setConfirmHandler} from "../overlay/confirm";
import type {ConfirmRequest} from "../overlay/confirm";
import {useUiLocale} from "../internal/locale";
import {ToastContext} from "../internal/toast";
import type {MessageApi, Toast} from "../internal/toast";

export function UIApp({children}: {children: ReactNode}) {
  const locale = useUiLocale();
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [confirmRequest, setConfirmRequest] = useState<ConfirmRequest | null>(null);
  // 把命令式 confirmDialog 接到本组件的 state 上：卸载时解绑，避免指向已卸载的 setState。
  useEffect(() => {
    setConfirmHandler((request) => setConfirmRequest(request));
    return () => {
      setConfirmHandler(null);
    };
  }, []);
  const settleConfirm = (ok: boolean) => {
    setConfirmRequest((current) => {
      current?.resolve(ok);
      return null;
    });
  };
  const push = useCallback((type: Toast["type"], content: ReactNode) => {
    const id = Date.now() + Math.random();
    setToasts((items) => [...items, {id, type, content}]);
    window.setTimeout(() => setToasts((items) => items.filter((item) => item.id !== id)), 3200);
  }, []);
  const api = useMemo<MessageApi>(
    () => ({
      success: (content) => push("success", content),
      info: (content) => push("info", content),
      warning: (content) => push("warning", content),
      error: (content) => push("error", content),
    }),
    [push],
  );
  return (
    <ToastContext.Provider value={api}>
      {children}
      {createPortal(
        <div className="ui-toasts" aria-live="polite">
          {toasts.map((toast) => (
            <div key={toast.id} className={cx("ui-toast", `ui-toast-${toast.type}`)}>
              {toast.type === "success" ? (
                <Check size={16} />
              ) : toast.type === "error" ? (
                <X size={16} />
              ) : toast.type === "warning" ? (
                <TriangleAlert size={16} />
              ) : (
                <Info size={16} />
              )}
              <span>{toast.content}</span>
            </div>
          ))}
        </div>,
        document.body,
      )}
      <Modal
        open={confirmRequest !== null}
        title={confirmRequest?.title}
        onCancel={() => settleConfirm(false)}
        footer={
          <>
            <Button onClick={() => settleConfirm(false)}>
              {confirmRequest?.cancelText ?? locale.cancel}
            </Button>
            <Button type="primary" danger={confirmRequest?.danger} onClick={() => settleConfirm(true)}>
              {confirmRequest?.okText ?? locale.confirm}
            </Button>
          </>
        }
      >
        {confirmRequest?.description}
      </Modal>
    </ToastContext.Provider>
  );
}
function useAppMessage() {
  return {message: useContext(ToastContext)};
}
export const App = Object.assign(UIApp, {useApp: useAppMessage});
