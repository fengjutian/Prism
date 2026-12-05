import {beforeEach, describe, expect, it, vi} from "vitest";
import {api, readCsrfToken} from "./api";

/**
 * Cookie 会话 + CSRF 的**客户端**这一半。
 *
 * 服务端只在「凭据来自 cookie」时校验 CSRF（见 `app/core/cookie_session.py`），
 * 所以前端必须做到三件事：
 *
 * 1. 请求带 cookie（`credentials:"include"`——默认的 `same-origin` 在跨源时不带）；
 * 2. 写方法带 `X-CSRF-Token`；
 * 3. **安全方法不带**——给 GET 加自定义头会让跨域 GET 变成「非简单请求」，
 *    浏览器先发 OPTIONS 预检。
 *
 * 没有 `csrf_token` cookie = 服务端没开 cookie 会话 → 一个头都不加，
 * 行为与改造前逐字节一致。
 */

const fetchMock = vi.fn();

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

function lastCall(): [string, RequestInit] {
  const call = fetchMock.mock.calls.at(-1);
  if (!call) throw new Error("没有发出请求");
  return [String(call[0]), (call[1] ?? {}) as RequestInit];
}

function headersOf(init: RequestInit): Record<string, string> {
  return (init.headers ?? {}) as Record<string, string>;
}

function clearCookie(name: string): void {
  document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
}

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(jsonResponse({access_token: "sess_x"}));
  vi.stubGlobal("fetch", fetchMock);
  sessionStorage.clear();
  localStorage.clear();
  clearCookie("csrf_token");
});

describe("CSRF token 的读取", () => {
  it("没有 csrf cookie 时读到空串", () => {
    expect(readCsrfToken()).toBe("");
  });

  it("读得到 cookie 里的值，并解开 URL 编码", () => {
    document.cookie = "csrf_token=a-b_c%3D%3D";
    expect(readCsrfToken()).toBe("a-b_c==");
  });

  it("只认 csrf_token，不被别的 cookie 干扰", () => {
    document.cookie = "other=zzz";
    document.cookie = "csrf_token=real";
    expect(readCsrfToken()).toBe("real");
  });
});

describe("请求头", () => {
  it("写方法在有 csrf cookie 时带上 X-CSRF-Token", async () => {
    document.cookie = "csrf_token=tok-1";

    await api.passwordLogin({username: "u", password: "p"});

    const [, init] = lastCall();
    expect(headersOf(init)["X-CSRF-Token"]).toBe("tok-1");
  });

  it("写方法在没有 csrf cookie 时不加这个头（服务端没开 cookie 会话）", async () => {
    await api.passwordLogin({username: "u", password: "p"});

    const [, init] = lastCall();
    expect(headersOf(init)["X-CSRF-Token"]).toBeUndefined();
  });

  it("安全方法不加这个头——加了会触发 CORS 预检", async () => {
    document.cookie = "csrf_token=tok-1";

    await api.me();

    const [, init] = lastCall();
    expect(headersOf(init)["X-CSRF-Token"]).toBeUndefined();
  });

  it("所有请求都带 credentials:include，否则跨源时浏览器不带 cookie", async () => {
    document.cookie = "csrf_token=tok-1";

    await api.me();
    expect(lastCall()[1].credentials).toBe("include");

    await api.passwordLogin({username: "u", password: "p"});
    expect(lastCall()[1].credentials).toBe("include");
  });

  it("带 token 时 Authorization 头照旧存在（现有客户端不受影响）", async () => {
    sessionStorage.setItem("agentPlatformAccessToken", "key-1");

    await api.me();

    const [, init] = lastCall();
    expect(headersOf(init).Authorization).toBe("Bearer key-1");
  });
});
