import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  get: vi.fn(() => ""),
  set: vi.fn(),
  me: vi.fn(),
}));

vi.mock("../api", () => ({
  keyStore: { get: mocks.get, set: mocks.set },
  api: { me: mocks.me },
}));

import { useAuth } from "./auth";

describe("auth store", () => {
  beforeEach(() => {
    useAuth.setState({ apiKey: "", me: null, rejected: false, loadingMe: false });
    mocks.get.mockReturnValue("");
  });

  it("signs in with a trimmed key and loads the principal", async () => {
    mocks.me.mockResolvedValue({ key_id: "k1", name: "admin", role: "admin", permissions: ["read"] });

    const ok = await useAuth.getState().signIn("  oak_test  ");

    expect(ok).toBe(true);
    expect(mocks.set).toHaveBeenCalledWith("oak_test");
    expect(useAuth.getState().apiKey).toBe("oak_test");
    expect(useAuth.getState().me?.role).toBe("admin");
    expect(useAuth.getState().rejected).toBe(false);
  });

  it("clears the session when the key is rejected", async () => {
    mocks.me.mockRejectedValue({ status: 401 });

    const ok = await useAuth.getState().signIn("oak_bad");

    expect(ok).toBe(false);
    expect(useAuth.getState().apiKey).toBe("");
    expect(useAuth.getState().me).toBeNull();
    expect(useAuth.getState().rejected).toBe(true);
    expect(mocks.set).toHaveBeenLastCalledWith("");
  });

  it("rethrows non-401 failures so the caller can show them", async () => {
    mocks.me.mockRejectedValue(new Error("network down"));

    await expect(useAuth.getState().signIn("oak_test")).rejects.toThrow("network down");
    expect(useAuth.getState().apiKey).toBe("");
  });

  it("expire() drops the key and marks the session rejected", () => {
    useAuth.setState({ apiKey: "oak_x", me: { key_id: "k1", name: "a", role: "admin", permissions: [] } });

    useAuth.getState().expire();

    expect(useAuth.getState().apiKey).toBe("");
    expect(useAuth.getState().me).toBeNull();
    expect(useAuth.getState().rejected).toBe(true);
  });

  it("signOut() clears the session without flagging rejection", () => {
    useAuth.setState({ apiKey: "oak_x", me: { key_id: "k1", name: "a", role: "admin", permissions: [] } });

    useAuth.getState().signOut();

    expect(useAuth.getState().apiKey).toBe("");
    expect(useAuth.getState().rejected).toBe(false);
  });
});
