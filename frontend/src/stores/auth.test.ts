import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  get: vi.fn(() => ""),
  set: vi.fn(),
  me: vi.fn(),
  // signOut() 会吊销服务端会话；令牌已失效也要静默失败，所以返回 resolved promise。
  passwordLogout: vi.fn(() => Promise.resolve()),
}));

vi.mock("../api", () => ({
  readCsrfToken: () => "",
  tokenStore: { get: mocks.get, set: mocks.set },
  api: { me: mocks.me, passwordLogout: mocks.passwordLogout },
}));

import { useAuth } from "./auth";

describe("auth store", () => {
  beforeEach(() => {
    useAuth.setState({ token: "", me: null, rejected: false, loadingMe: false });
    mocks.get.mockReturnValue("");
  });

  it("signs in with a trimmed access token and loads the principal", async () => {
    mocks.me.mockResolvedValue({ key_id: "k1", name: "admin", role: "admin", permissions: ["read"] });

    const ok = await useAuth.getState().signInWithToken("  token_test  ");

    expect(ok).toBe(true);
    expect(mocks.set).toHaveBeenCalledWith("token_test");
    expect(useAuth.getState().token).toBe("token_test");
    expect(useAuth.getState().me?.role).toBe("admin");
    expect(useAuth.getState().rejected).toBe(false);
  });

  it("clears the session when the token is rejected", async () => {
    mocks.me.mockRejectedValue({ status: 401 });

    const ok = await useAuth.getState().signInWithToken("bad_token");

    expect(ok).toBe(false);
    expect(useAuth.getState().token).toBe("");
    expect(useAuth.getState().me).toBeNull();
    expect(useAuth.getState().rejected).toBe(true);
    expect(mocks.set).toHaveBeenLastCalledWith("");
  });

  it("rethrows non-401 failures so the caller can show them", async () => {
    mocks.me.mockRejectedValue(new Error("network down"));

    await expect(useAuth.getState().signInWithToken("token_test")).rejects.toThrow("network down");
    // 非 401（网络/5xx）不清 token，方便直接重试
    expect(useAuth.getState().token).toBe("token_test");
  });

  it("expire() drops the token and marks the session rejected", () => {
    useAuth.setState({ token: "token_x", me: { key_id: "k1", name: "a", role: "admin", permissions: [] } });

    useAuth.getState().expire();

    expect(useAuth.getState().token).toBe("");
    expect(useAuth.getState().me).toBeNull();
    expect(useAuth.getState().rejected).toBe(true);
  });

  it("signOut() clears the session without flagging rejection", () => {
    useAuth.setState({ token: "token_x", me: { key_id: "k1", name: "a", role: "admin", permissions: [] } });

    useAuth.getState().signOut();

    expect(useAuth.getState().token).toBe("");
    expect(useAuth.getState().rejected).toBe(false);
  });
});
