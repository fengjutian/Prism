import {getApiBase} from "./config";

const TOKEN_STORAGE = "agentPlatformAccessToken";

/**
 * 传输层失败的两种来源：`aborted` 是调用方/页面主动取消，
 * `unreachable` 才是「请求没到达服务端」（连接被拒、DNS、CORS 拦截都会落到这里，
 * 浏览器不把 CORS 失败和连不上区分开）。
 */
export type ApiFailure = "aborted" | "timeout" | "unreachable";

export class ApiError extends Error {
  readonly status: number;
  /** 仅 status===0（请求没有拿到 HTTP 响应）时有意义。 */
  readonly failure: ApiFailure | "";
  readonly code?: string;
  retryAfter?: number;
  constructor(message: string, status: number, failure: ApiFailure | "" = "", code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.failure = failure;
    this.code = code;
  }
}

/** fetch 被 abort 时抛的是 DOMException(AbortError)，而不是普通 Error。 */
function isAbortError(error: unknown): boolean {
  return typeof error === "object" && error !== null && (error as {name?: unknown}).name === "AbortError";
}

/**
 * 登录后的 access token（OIDC 签发）只放在当前标签页的 sessionStorage 里，
 * 关掉标签页即失效，避免长期落盘。
 */
export const tokenStore = {
  get(): string {
    return sessionStorage.getItem(TOKEN_STORAGE) ?? "";
  },
  set(value: string): void {
    const trimmed = value.trim();
    if (trimmed) sessionStorage.setItem(TOKEN_STORAGE, trimmed);
    else sessionStorage.removeItem(TOKEN_STORAGE);
  },
};

/**
 * 双提交 token 的客户端一半：读 `csrf_token` cookie。
 *
 * 后端 `app/core/cookie_session.py` 把这个 cookie **故意设成非 HttpOnly**，
 * 就是为了让前端能读出来放进 `X-CSRF-Token` 头。
 *
 * 没有这个 cookie = 服务端没开 cookie 会话 → 一个头都不加（保持既有行为不变）。
 */
export function readCsrfToken(): string {
  if (typeof document === "undefined") return "";
  const hit = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith("csrf_token="));
  if (!hit) return "";
  try {
    return decodeURIComponent(hit.slice("csrf_token=".length));
  } catch {
    return hit.slice("csrf_token=".length);
  }
}

/**
 * 安全方法：不改状态，不需要 CSRF 头。
 *
 * **不要给 GET 加这个头**：自定义头会让跨域 GET 变成「非简单请求」，
 * 浏览器先发 OPTIONS 预检——仓库的 `requestHeaders` 注释里写过同一个坑。
 */
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS", "TRACE"]);

/** 写方法的 CSRF 头。没有 csrf cookie 就没有这个头（服务端没开 cookie 会话）。 */
function csrfHeaders(method: string): Record<string, string> {
  if (SAFE_METHODS.has(method.toUpperCase())) return {};
  const token = readCsrfToken();
  return token ? {"X-CSRF-Token": token} : {};
}

/**
 * 手写 fetch 用的统一初始化：带 cookie、带凭据、带 CSRF 头。
 *
 * `credentials:"include"` 是 cookie 会话的前提——默认的 `same-origin`
 * 在前后端不同源时**不会**带 cookie。
 */
export function authedInit(init: RequestInit | undefined, key: string): RequestInit {
  return {
    ...init,
    credentials: "include",
    headers: {
      ...(init?.headers as Record<string, string> | undefined),
      ...(key ? {Authorization: `Bearer ${key}`} : {}),
      ...csrfHeaders(init?.method ?? "GET"),
    },
  };
}

/** 把后端的统一错误信封翻译成可展示的文案，附上 request_id 便于排查。 */
async function readError(res: Response): Promise<{message: string; code?: string; retryAfter?: number}> {
  const text = await res.text();
  try {
    const body = JSON.parse(text);
    const err = body?.error;
    if (typeof err?.message === "string") {
      return {
        message: err.request_id ? `${err.message}（${err.request_id}）` : err.message,
        code: typeof err.code === "string" ? err.code : undefined,
        retryAfter: Number(err.details?.retry_after ?? res.headers.get("Retry-After")) || undefined,
      };
    }
  } catch {
    /* 非 JSON，回退到原文 */
  }
  return {message: text || `HTTP ${res.status}`};
}

export async function describeError(res: Response): Promise<string> {
  return (await readError(res)).message;
}

/**
 * 只在真有请求体时才带 Content-Type。
 *
 * 无体的 GET/DELETE 一旦带上这个头就不再是「简单请求」，浏览器会先发 OPTIONS 预检。
 * 桌面客户端的 health 探测是简单请求，所以预检被网关/代理挡掉时会出现
 * 「状态显示已连接、所有接口却都报连不上」——正是这条差异最容易误导人。
 */
function requestHeaders(init: RequestInit | undefined, key: string): Record<string, string> {
  return {
    ...(init?.body != null ? {"Content-Type": "application/json"} : {}),
    ...(key ? {Authorization: `Bearer ${key}`} : {}),
    ...csrfHeaders(init?.method ?? "GET"),
    ...(init?.headers as Record<string, string> | undefined),
  };
}

/**
 * fetch 抛错时浏览器不区分「连不上」与「被 CORS 拦下」，两者都是 TypeError。
 * 用一次 /health 探测把两种情况分开：健康检查通说明进程活着，
 * 健康检查成功只能说明服务可达，错误响应缺少 CORS 头也会触发同样的异常。
 */
async function describeTransportFailure(base: string): Promise<string> {
  if (base.startsWith("/")) return `无法连接服务端（${base}）。请确认后端已启动。`;
  try {
    const res = await fetch(`${new URL(base).origin}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(2000),
    });
    if (res.ok) {
      return `服务端健康检查通过，但浏览器无法读取接口响应（${base}）。请检查服务端错误日志和浏览器网络面板。`;
    }
  } catch {
    /* 探测也失败：确实连不上，走下面那句 */
  }
  return `无法连接服务端（${base}）。请确认后端已启动，且 CORS_ORIGINS 允许当前页面地址。`;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const key = tokenStore.get();
  const base = getApiBase();
  let res: Response;
  try {
    res = await fetch(`${base}${path}`, {
      ...init,
      credentials: "include",
      headers: requestHeaders(init, key),
    });
  } catch (error) {
    if (init?.signal?.reason?.name === "TimeoutError") {
      throw new ApiError("请求超时，请重试。", 0, "timeout");
    }
    // 主动取消不是「后端挂了」，两句文案不能共用：
    // 否则切页/超时也会弹「请确认后端已启动」，把人引到错误的方向。
    if (isAbortError(error)) {
      throw new ApiError("请求已取消（页面已切换或连接超时）", 0, "aborted");
    }
    throw new ApiError(await describeTransportFailure(base), 0, "unreachable");
  }
  try {
    if (!res.ok) {
      const {message, code, retryAfter} = await readError(res);
      const error = new ApiError(message, res.status, "", code);
      if (res.status === 429 && code === "rate_limited") error.retryAfter = retryAfter;
      throw error;
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  } catch (error) {
    if (init?.signal?.reason?.name === "TimeoutError") {
      throw new ApiError("请求超时，请重试。", 0, "timeout");
    }
    throw error;
  }
}
