import {beforeEach, describe, expect, it, vi} from "vitest";
import {
  DEFAULT_API_BASE,
  SERVER_CHANGED_EVENT,
  SERVER_STORAGE_KEY,
  WEB_API_BASE,
  getApiBase,
  normalizeApiBase,
  resetApiBase,
  serverAddress,
  serverHost,
  setApiBase,
} from "./config";

beforeEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe("normalizeApiBase", () => {
  it("为裸主机补全协议与 /api/v1", () => {
    expect(normalizeApiBase("localhost:8000")).toBe("http://localhost:8000/api/v1");
  });

  it("保留已经完整的 API 基地址", () => {
    expect(normalizeApiBase("https://agents.example.com/api/v1/")).toBe("https://agents.example.com/api/v1");
  });

  it("保留网关子路径", () => {
    expect(normalizeApiBase("https://example.com/agent-os")).toBe("https://example.com/agent-os/api/v1");
  });

  it("拒绝非 HTTP 协议", () => {
    expect(() => normalizeApiBase("file:///etc/passwd")).toThrow();
  });
});

describe("运行时服务器设置", () => {
  it("浏览器默认走同源 /api，桌面端才使用本地绝对地址", () => {
    expect(getApiBase()).toBe(WEB_API_BASE);
    expect(DEFAULT_API_BASE).toBe("http://127.0.0.1:18765/api/v1");
  });

  it("保存后立即用于请求，并能派发变更事件", () => {
    const listener = vi.fn();
    window.addEventListener(SERVER_CHANGED_EVENT, listener);

    const base = setApiBase("http://10.0.0.8:9000");
    expect(base).toBe("http://10.0.0.8:9000/api/v1");
    expect(localStorage.getItem(SERVER_STORAGE_KEY)).toBe(base);
    expect(getApiBase()).toBe(base);
    expect(serverAddress()).toBe("http://10.0.0.8:9000");
    expect(serverHost()).toBe("10.0.0.8:9000");
    expect(listener).toHaveBeenCalledOnce();

    window.removeEventListener(SERVER_CHANGED_EVENT, listener);
  });

  it("重置后回到构建时配置", () => {
    setApiBase("http://example.test");
    resetApiBase();
    expect(localStorage.getItem(SERVER_STORAGE_KEY)).toBeNull();
    expect(getApiBase()).toBe(WEB_API_BASE);
  });
});
