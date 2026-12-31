import {beforeEach, describe, expect, it, vi} from "vitest";

vi.mock("../../api", () => ({
  ApiError: class ApiError extends Error {
    readonly status: number;
    readonly failure: string;
    constructor(message: string, status: number, failure = "") {
      super(message);
      this.status = status;
      this.failure = failure;
    }
  },
}));

import {ApiError} from "../../api";
import {useUi} from "./index";

describe("ui store", () => {
  it("普通提示 4 秒后关闭，重复提示重新计时，不影响错误计时", () => {
    vi.useFakeTimers();
    try {
      const ui = useUi.getState();
      ui.setNotice("saved");
      vi.advanceTimersByTime(3000);
      ui.setError("failed");
      ui.setNotice("saved");
      vi.advanceTimersByTime(3999);
      expect(useUi.getState().notice).toBe("saved");
      vi.advanceTimersByTime(1);
      expect(useUi.getState().notice).toBe("");
      expect(useUi.getState().error).toBe("failed");
      vi.advanceTimersByTime(2000);
      expect(useUi.getState()).toMatchObject({error: "", errorKind: ""});
      ui.setNotice("done");
      ui.clearNotice();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("restarts the error timeout and cancels it on dismissal or network failure", () => {
    vi.useFakeTimers();
    try {
      const ui = useUi.getState();
      ui.setError("first");
      vi.advanceTimersByTime(5000);
      ui.handle(new ApiError("unavailable", 404));
      vi.advanceTimersByTime(5999);
      expect(useUi.getState().error).toBe("unavailable");
      vi.advanceTimersByTime(1);
      expect(useUi.getState()).toMatchObject({error: "", errorKind: ""});
      ui.setError("dismiss");
      ui.clearError();
      expect(vi.getTimerCount()).toBe(0);
      ui.setError("failed");
      ui.handle(new ApiError("offline", 0));
      vi.advanceTimersByTime(10000);
      expect(useUi.getState()).toMatchObject({error: "offline", errorKind: "network"});
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not restart the error timeout for an identical repeated error", () => {
    vi.useFakeTimers();
    try {
      useUi.setState({error: "", errorKind: "", notice: "", onUnauthorized: null});
      const ui = useUi.getState();
      ui.setError("same");
      vi.advanceTimersByTime(5000);
      ui.setError("same");
      vi.advanceTimersByTime(1000);
      expect(useUi.getState().error).toBe("");
    } finally {
      vi.useRealTimers();
    }
  });

  beforeEach(() => {
    useUi.setState({error: "", errorKind: "", notice: "", onUnauthorized: null});
  });

  it("stores and clears error/notice text", () => {
    useUi.getState().setError("boom");
    useUi.getState().setNotice("saved");
    expect(useUi.getState().error).toBe("boom");
    expect(useUi.getState().notice).toBe("saved");

    useUi.getState().clearError();
    useUi.getState().clearNotice();
    expect(useUi.getState().error).toBe("");
    expect(useUi.getState().notice).toBe("");
  });

  it("routes 401 to the registered unauthorized handler instead of the banner", () => {
    const onUnauthorized = vi.fn();
    useUi.getState().setUnauthorizedHandler(onUnauthorized);

    useUi.getState().handle(new ApiError("nope", 401));

    expect(onUnauthorized).toHaveBeenCalledOnce();
    expect(useUi.getState().error).toBe("");
  });

  it("shows non-401 errors in the banner", () => {
    const onUnauthorized = vi.fn();
    useUi.getState().setUnauthorizedHandler(onUnauthorized);

    useUi.getState().handle(new ApiError("bad request", 422));

    expect(onUnauthorized).not.toHaveBeenCalled();
    expect(useUi.getState().error).toBe("bad request");
    expect(useUi.getState().errorKind).toBe("other");
  });

  it("marks status 0 as a network error so the banner can offer server settings", () => {
    useUi.getState().handle(new ApiError("无法连接服务端", 0));

    expect(useUi.getState().errorKind).toBe("network");
    useUi.getState().clearError();
    expect(useUi.getState().errorKind).toBe("");
  });

  it("silences aborted requests instead of blaming the server", () => {
    useUi.getState().handle(new ApiError("请求已取消", 0, "aborted"));

    expect(useUi.getState().error).toBe("");
    expect(useUi.getState().errorKind).toBe("");
  });

  it("stringifies non-Error throwables", () => {
    useUi.getState().handle("plain failure");
    expect(useUi.getState().error).toBe("plain failure");
  });
});
