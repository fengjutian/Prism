import {beforeEach, describe, expect, it, vi} from "vitest";
import {finishOidcLogin} from "./oidc";

const PENDING_KEY = "agent_platform.oidc.pending";

function seed(overrides: Record<string, unknown> = {}) {
  sessionStorage.setItem(
    PENDING_KEY,
    JSON.stringify({
      state: "state-1",
      verifier: "verifier-1",
      redirectUri: "http://localhost:5173/auth/callback",
      tokenEndpoint: "https://idp.example.com/token",
      returnTo: "/org",
      createdAt: Date.now(),
      ...overrides,
    }),
  );
}

describe("OIDC 回调", () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  it("校验 state 后用 code_verifier 换取 access token", async () => {
    seed();
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({access_token: "access-1", token_type: "Bearer"}),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await finishOidcLogin(new URLSearchParams({code: "code-1", state: "state-1"}));

    expect(result).toEqual({accessToken: "access-1", returnTo: "/org"});
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://idp.example.com/token");
    const body = String(init.body);
    expect(body).toContain("grant_type=authorization_code");
    expect(body).toContain("code_verifier=verifier-1");
    expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
  });

  it("state 不匹配时拒绝", async () => {
    seed();
    await expect(finishOidcLogin(new URLSearchParams({code: "c", state: "other"}))).rejects.toThrow("state");
  });

  it("把 IdP 的错误描述抛给页面", async () => {
    await expect(
      finishOidcLogin(
        new URLSearchParams({
          error: "access_denied",
          error_description: "用户取消授权",
          state: "s",
        }),
      ),
    ).rejects.toThrow("用户取消授权");
  });

  it("缺少登录会话时提示重新登录", async () => {
    await expect(finishOidcLogin(new URLSearchParams({code: "c", state: "s"}))).rejects.toThrow(
      "登录会话已丢失",
    );
  });
});
