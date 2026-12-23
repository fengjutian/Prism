import {Popover as BasePopover} from "@base-ui/react/popover";
import type {ReactNode} from "react";
import {Button} from "../form/button";
import {useUiLocale} from "../internal/locale";

export function Popconfirm({
  title,
  description,
  onConfirm,
  okText,
  cancelText,
  danger = false,
  children,
  disabled,
}: {
  title?: ReactNode;
  description?: ReactNode;
  onConfirm?: () => void;
  okText?: ReactNode;
  cancelText?: ReactNode;
  danger?: boolean;
  children: ReactNode;
  disabled?: boolean;
}) {
  const locale = useUiLocale();
  return (
    <BasePopover.Root>
      <BasePopover.Trigger disabled={disabled} render={<span className="ui-popconfirm-anchor" />}>
        {children}
      </BasePopover.Trigger>
      <BasePopover.Portal>
        <BasePopover.Positioner sideOffset={10} arrowPadding={12}>
          <BasePopover.Popup className="ui-popconfirm">
            <BasePopover.Arrow className="ui-popconfirm-arrow" />
            {title && <div className="ui-popconfirm-title">{title}</div>}
            {description && <div className="ui-popconfirm-description">{description}</div>}
            <div className="ui-popconfirm-actions">
              <BasePopover.Close render={<Button size="small" />}>
                {cancelText ?? locale.cancel}
              </BasePopover.Close>
              <BasePopover.Close
                render={<Button size="small" type="primary" danger={danger} onClick={onConfirm} />}
              >
                {okText ?? locale.confirm}
              </BasePopover.Close>
            </div>
          </BasePopover.Popup>
        </BasePopover.Positioner>
      </BasePopover.Portal>
    </BasePopover.Root>
  );
}
