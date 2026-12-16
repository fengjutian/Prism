import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {X} from "lucide-react";
import type {ReactNode} from "react";
import {useUiLocale} from "../internal/locale";

export function Dialog({
  open,
  onOpenChange,
  title,
  children,
  wide = false,
  closeLabel,
  closeDisabled = false,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: ReactNode;
  wide?: boolean;
  closeLabel?: string;
  closeDisabled?: boolean;
}) {
  const locale = useUiLocale();
  return (
    <BaseDialog.Root open={open} onOpenChange={onOpenChange}>
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="ctl-dialog-backdrop" />
        <BaseDialog.Popup className={wide ? "ctl-dialog-popup ctl-dialog-popup-wide" : "ctl-dialog-popup"}>
          <header className="ctl-dialog-header">
            <BaseDialog.Title>{title}</BaseDialog.Title>
            <BaseDialog.Close
              type="button"
              className="ctl-dialog-close"
              aria-label={closeLabel ?? locale.close}
              disabled={closeDisabled}
            >
              <X size={18} />
            </BaseDialog.Close>
          </header>
          {children}
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
