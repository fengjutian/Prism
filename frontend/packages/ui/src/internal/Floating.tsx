import {useEffect, useLayoutEffect, useRef, useState} from "react";
import type {ReactNode} from "react";
import {createPortal} from "react-dom";
import {cx} from "./cx";

/**
 * 浮层的定位与关闭行为：贴边时自动翻转、点外部 / Esc / 窗口 resize 关闭。
 * Dropdown / Popconfirm / Tooltip / Select 的弹层都复用它。
 */
export type FloatingProps = {
  anchor: HTMLElement | null;
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  className?: string;
  width?: number;
};

export function Floating({anchor, open, onClose, children, className, width}: FloatingProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState({left: 0, top: 0});
  useLayoutEffect(() => {
    if (!open || !anchor) return;
    const rect = anchor.getBoundingClientRect();
    const height = ref.current?.offsetHeight ?? 0;
    const width_ = ref.current?.offsetWidth ?? width ?? 220;
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - width_ - 12));
    // 底部空间不够就向上展开，避免菜单被视口裁掉。
    const top =
      rect.bottom + 6 + height <= window.innerHeight - 8
        ? rect.bottom + 6
        : Math.max(8, rect.top - height - 6);
    setPos({left, top});
  }, [open, anchor, width]);
  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      const target = event.target as Node;
      if (ref.current?.contains(target) || anchor?.contains(target)) return;
      onClose();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onClose);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onClose);
    };
  }, [open, anchor, onClose]);
  if (!open) return null;
  return createPortal(
    <div
      ref={ref}
      className={cx("ui-popup", className)}
      style={{position: "fixed", left: pos.left, top: pos.top, zIndex: 2300, minWidth: width}}
    >
      {children}
    </div>,
    document.body,
  );
}
