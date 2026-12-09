import {useEffect, useRef, useState} from "react";
import type {ReactNode} from "react";
import {Check, Copy} from "lucide-react";
import {useUiLocale} from "../internal/locale";
import type {Size} from "../internal/types";
import {Button} from "./button";

/**
 * 复制按钮：点一下把 `value` 写入剪贴板，图标与文案在 1.5s 内切成“已复制”。
 *
 * 把“写剪贴板 + 成功态 + 定时复位 + 失败兜底”收在一处，调用方只需要给值，
 * 不用每处都写一套 `setCopied` / `setTimeout`。
 */
export type CopyButtonProps = {
  /** 要写入剪贴板的文本。 */
  value: string;
  /** 显示文案；不传则只显示图标（用 `aria-label` 兜底无障碍）。 */
  label?: ReactNode;
  size?: Size;
  className?: string;
  disabled?: boolean;
  /** 复制成功后的回调，例如弹一条 toast。 */
  onCopied?: () => void;
  /** 复制失败回调；不传则静默失败（例如浏览器不允许剪贴板时）。 */
  onError?: (error: unknown) => void;
  /** “已复制”状态的持续时间，默认 1500ms。 */
  feedbackMs?: number;
};

export function CopyButton({
  value,
  label,
  size = "small",
  className,
  disabled,
  onCopied,
  onError,
  feedbackMs = 1500,
}: CopyButtonProps) {
  const locale = useUiLocale();
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current != null) window.clearTimeout(timer.current);
    },
    [],
  );

  const copy = async () => {
    try {
      if (!navigator.clipboard) throw new Error("clipboard unavailable");
      await navigator.clipboard.writeText(value);
      setCopied(true);
      if (timer.current != null) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), feedbackMs);
      onCopied?.();
    } catch (error) {
      onError?.(error);
    }
  };

  return (
    <Button
      type="text"
      size={size}
      className={className}
      disabled={disabled}
      aria-label={label ? undefined : copied ? locale.copied : locale.copy}
      icon={copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
      onClick={() => void copy()}
    >
      {label === undefined ? null : copied ? locale.copied : label}
    </Button>
  );
}
