import {useCallback, useEffect, useRef} from "react";

/**
 * 默认立即执行一次任务，之后每隔 intervalMs 执行；文档隐藏时不请求，重新可见时立即补一次。
 * 需要由调用方控制首次执行时机时，可传入 immediate=false。
 * 同一时间只允许一个任务在跑，返回的 refresh 可以手动触发一次。
 *
 * The task is responsible for handling its own errors.
 */
export function usePolling(
  task: () => Promise<void>,
  intervalMs: number,
  enabled = true,
  immediate = true,
) {
  const taskRef = useRef(task);
  taskRef.current = task;
  const runningRef = useRef(false);
  const run = useCallback(async () => {
    if (runningRef.current) return;
    runningRef.current = true;
    try {
      await taskRef.current();
    } finally {
      runningRef.current = false;
    }
  }, []);
  useEffect(() => {
    if (!enabled) return;
    if (immediate) void run();
    const timer = window.setInterval(() => {
      if (!document.hidden) void run();
    }, intervalMs);
    const onVisibilityChange = () => {
      if (!document.hidden) void run();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [enabled, intervalMs, run, immediate]);
  return run;
}
