import type {ReactNode} from "react";
import {Modal} from "./modal";

/** Compatibility wrapper. New business dialogs should use Modal directly. */
export function Dialog({
  open,
  onOpenChange,
  title,
  children,
  wide = false,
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
  return (
    <Modal
      open={open}
      title={title}
      width={wide ? 880 : 520}
      footer={null}
      closable={!closeDisabled}
      onCancel={() => onOpenChange(false)}
    >
      {children}
    </Modal>
  );
}
