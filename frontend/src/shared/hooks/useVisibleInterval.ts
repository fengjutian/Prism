import {useEffect, useRef} from "react";

/**
 * 定时执行同步回调；文档隐藏时跳过，重新可见时立即补一次。
 * 用于计时器等不适合异步去重的场景。
 */
export function useVisibleInterval(
  callback: () => void,
  intervalMs: number,
  enabled = true,
  immediate = false,
) {
  const callbackRef = useRef(callback);
  callbackRef.current = callback;
  useEffect(() => {
    if (!enabled) return;
    if (immediate) callbackRef.current();
    const timer = window.setInterval(() => {
      if (!document.hidden) callbackRef.current();
    }, intervalMs);
    const onVisibilityChange = () => {
      if (!document.hidden) callbackRef.current();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [enabled, intervalMs, immediate]);
}
