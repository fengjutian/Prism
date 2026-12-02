import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import type {ComponentProps, ReactNode} from "react";
import "./controls.css";

export function Button({variant="default",className="",type="button",...props}:
  ComponentProps<"button">&{variant?:"default"|"primary"|"link"|"danger"}) {
  return <button {...props} type={type} className={`ui-button ui-button-${variant} ${className}`}/>;
}

export function Input(props:ComponentProps<"input">) {
  return <input {...props} className={`ui-input ${props.className ?? ""}`}/>;
}

export function Table(props:ComponentProps<"table">) {
  return <div className="ui-table-scroll"><table {...props} className="ui-table"/></div>;
}

export function Dialog({open,onOpenChange,title,children}:{
  open:boolean;onOpenChange:(open:boolean)=>void;title:string;children:ReactNode;
}) {
  return <BaseDialog.Root open={open} onOpenChange={onOpenChange}>
    <BaseDialog.Portal>
      <BaseDialog.Backdrop className="ui-dialog-backdrop"/>
      <BaseDialog.Popup className="ui-dialog-popup">
        <BaseDialog.Title>{title}</BaseDialog.Title>
        {children}
      </BaseDialog.Popup>
    </BaseDialog.Portal>
  </BaseDialog.Root>;
}
