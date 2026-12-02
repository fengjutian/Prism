/**
 * Runtime connection settings for the desktop client.
 *
 * The browser build keeps the historical Vite environment behaviour. The
 * packaged Tauri app has no build-time knowledge of the user's server, so the
 * address can be changed from the login screen and Settings page. All API
 * helpers read this value per request, which means a reconnect takes effect
 * without rebuilding the app.
 */

/** Packaged desktop default: the embedded sidecar listens on this loopback port. */
export const DEFAULT_API_BASE = "http://127.0.0.1:18765/api/v1";
/** 浏览器构建走同源 /api，交给 Vite / nginx 反向代理，天然没有 CORS。 */
export const WEB_API_BASE = "/api/v1";

export function isDesktopRuntime(): boolean {
  return typeof window !== "undefined"
    && ("__TAURI_INTERNALS__" in window || "__TAURI__" in window);
}
export const SERVER_STORAGE_KEY = "agent-platform.api-base";
export const SERVER_CHANGED_EVENT = "agent-platform:server-changed";

/**
 * Accepts either a server root (`http://host:8000`) or a complete API base
 * (`http://host:8000/api/v1`) and returns the canonical API base.
 */
export function normalizeApiBase(input: string): string {
  let value = input.trim();
  if (!value) return "";
  if (value.includes("://") && !/^https?:\/\//i.test(value)) {
    throw new Error("仅支持 http:// 或 https:// 地址");
  }
  if (!/^https?:\/\//i.test(value)) value = `http://${value}`;
  const url = new URL(value);
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error("仅支持 http:// 或 https:// 地址");
  }
  url.hash = "";
  url.search = "";
  let path = url.pathname.replace(/\/+/g, "/").replace(/\/+$/, "");
  if (!path.toLowerCase().endsWith("/api/v1")) path = `${path}/api/v1`;
  url.pathname = path;
  return url.toString().replace(/\/$/, "");
}

export function getApiBase(): string {
  try {
    const saved = localStorage.getItem(SERVER_STORAGE_KEY);
    if (saved) return normalizeApiBase(saved);
  } catch {
    /* Storage can be unavailable in hardened webviews. */
  }
  const envBase = import.meta.env.VITE_API_BASE_URL;
  if (envBase) {
    try {
      return envBase.startsWith("/") ? envBase : normalizeApiBase(envBase);
    } catch {
      /* fall through to the runtime default */
    }
  }
  return isDesktopRuntime() ? DEFAULT_API_BASE : WEB_API_BASE;
}

/** Saves the server address and returns the canonical API base. */
export function setApiBase(input: string): string {
  const normalized = normalizeApiBase(input);
  if (!normalized) throw new Error("服务器地址不能为空");
  localStorage.setItem(SERVER_STORAGE_KEY, normalized);
  window.dispatchEvent(new CustomEvent(SERVER_CHANGED_EVENT, {detail: normalized}));
  return normalized;
}

export function resetApiBase(): void {
  try {
    localStorage.removeItem(SERVER_STORAGE_KEY);
  } catch {
    /* Ignore unavailable storage. */
  }
  window.dispatchEvent(new CustomEvent(SERVER_CHANGED_EVENT, {detail: getApiBase()}));
}

export function serverOrigin(base = getApiBase()): string {
  if (base.startsWith("/")) return window.location.origin;
  return new URL(base).origin;
}

/** A short, human-friendly form of the configured server. */
export function serverAddress(base = getApiBase()): string {
  if (base.startsWith("/")) return window.location.origin;
  const url = new URL(base);
  const path = url.pathname.replace(/\/api\/v1\/?$/i, "");
  return `${url.origin}${path === "/" ? "" : path}`;
}

export function serverHost(base = getApiBase()): string {
  if (base.startsWith("/")) return window.location.host;
  return new URL(base).host;
}
