import {useEffect} from "react";
import {create} from "zustand";
import {SERVER_CHANGED_EVENT, serverAddress, serverOrigin} from "../client/config";

export type ServerStatus = "checking" | "online" | "offline";

export interface ServerHealth {
  status: ServerStatus;
  address: string;
  version: string;
  check: () => void;
}

interface ServerHealthState {
  status: ServerStatus;
  address: string;
  version: string;
}

const useServerHealth = create<ServerHealthState>(() => ({
  status: "checking",
  address: serverAddress(),
  version: "",
}));

let subscribers = 0;
let interval: number | undefined;
let probeController: AbortController | null = null;

async function probe(): Promise<void> {
  probeController?.abort();
  const controller = new AbortController();
  probeController = controller;
  useServerHealth.setState({status: "checking", address: serverAddress()});
  try {
    const res = await fetch(`${serverOrigin()}/health`, {
      signal: controller.signal,
      cache: "no-store",
    });
    const body = res.ok ? ((await res.json().catch(() => ({}))) as {version?: string}) : {};
    if (controller.signal.aborted) return;
    useServerHealth.setState({
      status: res.ok ? "online" : "offline",
      version: typeof body.version === "string" ? body.version : "",
      address: serverAddress(),
    });
  } catch {
    if (!controller.signal.aborted) {
      useServerHealth.setState({status: "offline", address: serverAddress()});
    }
  } finally {
    if (probeController === controller) probeController = null;
  }
}

function startMonitoring(): void {
  subscribers += 1;
  if (subscribers > 1) return;
  void probe();
  interval = window.setInterval(() => void probe(), 30_000);
  window.addEventListener(SERVER_CHANGED_EVENT, probe);
  // 回到窗口时立刻补一次探测，服务端重启/升级后版本号不用等轮询。
  window.addEventListener("focus", probe);
  document.addEventListener("visibilitychange", onVisibilityChange);
}

function stopMonitoring(): void {
  subscribers = Math.max(0, subscribers - 1);
  if (subscribers > 0) return;
  if (interval !== undefined) window.clearInterval(interval);
  interval = undefined;
  probeController?.abort();
  probeController = null;
  window.removeEventListener(SERVER_CHANGED_EVENT, probe);
  window.removeEventListener("focus", probe);
  document.removeEventListener("visibilitychange", onVisibilityChange);
}

function onVisibilityChange(): void {
  if (document.visibilityState === "visible") void probe();
}

/**
 * Shared health polling. Any number of chrome components can subscribe without
 * creating duplicate requests; one probe is reused for the whole window.
 */
export function useServerStatus(): ServerHealth {
  const status = useServerHealth((state) => state.status);
  const address = useServerHealth((state) => state.address);
  const version = useServerHealth((state) => state.version);

  useEffect(() => {
    startMonitoring();
    return stopMonitoring;
  }, []);

  return {status, address, version, check: () => void probe()};
}
