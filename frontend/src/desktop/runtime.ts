import {SERVER_STORAGE_KEY} from "../client/config";

/** Thin, browser-safe wrappers around the Tauri runtime. */

export interface NativeClientInfo {
  standalone: boolean;
  name: string;
  version: string;
  tauriVersion: string;
  platform: string;
  arch: string;
}

export function shouldPromptForServer(info: Pick<NativeClientInfo, "standalone">): boolean {
  if (info.standalone || import.meta.env.VITE_API_BASE_URL?.trim()) return false;
  try {
    return !localStorage.getItem(SERVER_STORAGE_KEY)?.trim();
  } catch {
    return true;
  }
}

export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export function isMacOS(): boolean {
  return typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);
}

async function currentWindow() {
  if (!isTauri()) return null;
  const {getCurrentWindow} = await import("@tauri-apps/api/window");
  return getCurrentWindow();
}

export async function minimizeWindow(): Promise<void> {
  await (await currentWindow())?.minimize();
}

export async function toggleMaximizeWindow(): Promise<void> {
  await (await currentWindow())?.toggleMaximize();
}

export async function closeWindow(): Promise<void> {
  await (await currentWindow())?.close();
}

export async function isWindowMaximized(): Promise<boolean> {
  return (await (await currentWindow())?.isMaximized()) ?? false;
}

export async function onWindowResized(handler: () => void): Promise<() => void> {
  const win = await currentWindow();
  if (!win) return () => undefined;
  return win.onResized(() => handler());
}

export async function loadClientInfo(): Promise<NativeClientInfo | null> {
  if (!isTauri()) return null;
  const {invoke} = await import("@tauri-apps/api/core");
  const info = await invoke<NativeClientInfo>("client_info");
  // Cargo stores the fourth numeric version component as SemVer build metadata.
  return {...info, version: info.version.replace(/^(\d+\.\d+\.\d+)\+(\d+)$/, "$1.$2")};
}
