import {beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "./api";

/**
 * 这批新增的接口（按人存储 / MCP 双传输 / 市场 zip 上传）前端这一侧全是
 * 「拼对 URL、带对方法、带对请求体」——拼错了服务端会 404 或 422，
 * 而界面上的表现只是「点一下没反应」。这里把请求形状钉住。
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

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(jsonResponse({}));
  vi.stubGlobal("fetch", fetchMock);
  sessionStorage.clear();
  localStorage.clear();
  sessionStorage.setItem("agentPlatformAccessToken", "key-1");
});

describe("传输层失败", () => {
  it("连不上时抛 status 0 且 failure=unreachable", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));

    await expect(api.me()).rejects.toMatchObject({status: 0, failure: "unreachable"});
  });

  it("请求被取消时标成 failure=aborted，不冒充「后端挂了」", async () => {
    const aborted = Object.assign(new Error("The user aborted a request."), {name: "AbortError"});
    fetchMock.mockRejectedValue(aborted);

    await expect(api.me()).rejects.toMatchObject({status: 0, failure: "aborted"});
  });
});

describe("MCP 市场 zip 上传", () => {
  it("POST 到 /mcp/market/upload 并带 multipart 表单", async () => {
    fetchMock.mockResolvedValue(jsonResponse({name: "demo"}));
    const file = new File(["zip-bytes"], "demo.zip", {type: "application/zip"});

    await api.uploadMcpPackage(file);

    const [url, init] = lastCall();
    expect(url).toContain("/api/v1/mcp/market/upload");
    expect(init.method).toBe("POST");
    // 表单里字段名必须是 "file"——服务端按这个名字收。
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).get("file")).toBe(file);
  });

  it("带上 Authorization 头", async () => {
    fetchMock.mockResolvedValue(jsonResponse({name: "demo"}));
    await api.uploadMcpPackage(new File(["x"], "a.zip"));
    const [, init] = lastCall();
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer key-1");
  });

  it("服务端报错时抛 ApiError 并带上状态码", async () => {
    fetchMock.mockResolvedValue(jsonResponse({error: {message: "包不合法"}}, 422));
    await expect(api.uploadMcpPackage(new File(["x"], "a.zip"))).rejects.toMatchObject({status: 422});
  });
});

describe("按人存储", () => {
  it("GET 当前租户里的人", async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await api.users();
    const [url, init] = lastCall();
    expect(url).toContain("/api/v1/users");
    expect(init.method).toBeUndefined();
  });

  it("POST 手工建人", async () => {
    fetchMock.mockResolvedValue(jsonResponse({id: "u1"}));
    await api.createUser({display_name: "张三"});
    const [url, init] = lastCall();
    expect(url).toContain("/api/v1/users");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({display_name: "张三"});
  });

  it("GET 租户里的人（含每人名下密钥）", async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await api.adminTenantUsers("t1");
    const [url] = lastCall();
    expect(url).toContain("/api/v1/admin/tenants/t1/users");
  });

  it("PATCH 把密钥改绑到人", async () => {
    fetchMock.mockResolvedValue(jsonResponse({id: "k1"}));
    await api.rebindApiKeyUser("t1", "k1", "u1");
    const [url, init] = lastCall();
    expect(url).toContain("/api/v1/admin/tenants/t1/api-keys/k1");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({user_id: "u1"});
  });

  it("路径里的标识符要转义", async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await api.adminTenantUsers("a b/c");
    const [url] = lastCall();
    expect(url).toContain("/api/v1/admin/tenants/a%20b%2Fc/users");
  });
});

describe("运行列表的筛选与分页", () => {
  it("把筛选与翻页参数都拼进查询串，搜索词去首尾空白", async () => {
    fetchMock.mockResolvedValue(jsonResponse({items: [], total: 0, limit: 20, offset: 40}));

    await api.runs({limit: 20, offset: 40, agent_id: "agent-1", status: "failed", q: "  run_abc  "});

    const params = new URL(lastCall()[0], "http://localhost").searchParams;
    expect(params.get("limit")).toBe("20");
    expect(params.get("offset")).toBe("40");
    expect(params.get("agent_id")).toBe("agent-1");
    expect(params.get("status")).toBe("failed");
    expect(params.get("q")).toBe("run_abc");
  });

  it("没有筛选时不发空参数，只带默认 limit", async () => {
    fetchMock.mockResolvedValue(jsonResponse({items: [], total: 0, limit: 20, offset: 0}));

    await api.runs();

    const params = new URL(lastCall()[0], "http://localhost").searchParams;
    expect([...params.keys()]).toEqual(["limit"]);
    expect(params.get("limit")).toBe("20");
  });

  it("事件流分页：offset 为 0 时不发多余参数，但仍显式给 limit", async () => {
    fetchMock.mockResolvedValue(jsonResponse({items: [], total: 0, limit: 20, offset: 0}));

    await api.runEvents("run_1", {limit: 20, offset: 0});

    const url = lastCall()[0];
    expect(url).toContain("/api/v1/runs/run_1/events");
    const params = new URL(url, "http://localhost").searchParams;
    expect(params.get("limit")).toBe("20");
    expect(params.has("offset")).toBe(false);
  });
});

describe("默认模型", () => {
  it("GET /models/default 返回生效值与来源", async () => {
    fetchMock.mockResolvedValue(jsonResponse({model: "dir-model", source: "catalog"}));

    const result = await api.defaultModel();

    const [url, init] = lastCall();
    expect(url).toContain("/api/v1/models/default");
    expect(init.method).toBeUndefined();
    expect(result).toEqual({model: "dir-model", source: "catalog"});
  });

  it("PUT 带 {model} 请求体（空串表示取消设置）", async () => {
    fetchMock.mockResolvedValue(jsonResponse({model: "env-model", source: "env"}));

    await api.saveDefaultModel("");

    const [url, init] = lastCall();
    expect(url).toContain("/api/v1/models/default");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(String(init.body))).toEqual({model: ""});
  });
});

describe("自动模型切换", () => {
  it("读取并保存有序备用模型链", async () => {
    const policy = {
      rules: [
        {
          id: "rule-minimax",
          primary_model: "local:minimax:MiniMax-M3.1-Flash",
          fallback_models: ["local:deepseek:deepseek-v4-pro"],
        },
      ],
    };
    fetchMock.mockResolvedValueOnce(jsonResponse(policy)).mockResolvedValueOnce(jsonResponse(policy));

    expect(await api.modelFailover()).toEqual(policy);
    expect(lastCall()[0]).toContain("/api/v1/models/failover");

    await api.saveModelFailover(policy);
    const [url, init] = lastCall();
    expect(url).toContain("/api/v1/models/failover");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(String(init.body))).toEqual(policy);
  });
});

describe("请求头只在有请求体时才带 Content-Type", () => {
  it("GET 不发 Content-Type：无体的简单请求不该被升成 OPTIONS 预检", async () => {
    await api.me();
    const [, init] = lastCall();
    expect((init.headers as Record<string, string>)["Content-Type"]).toBeUndefined();
  });

  it("PUT 仍带 application/json，服务端才能解析请求体", async () => {
    await api.savePreferences({theme: "dark"});
    const [, init] = lastCall();
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
  });
});

describe("传输层失败的提示要能指向真正的原因", () => {
  it("health 能通、接口却拿不到响应时，提示检查服务端日志", async () => {
    // 指向绝对地址时 /health 才有独立的源可探测（浏览器构建是同源 /api/v1）。
    localStorage.setItem("agent-platform.api-base", "http://127.0.0.1:8000");
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/health")) return jsonResponse({status: "ok"});
      throw new TypeError("Failed to fetch");
    });

    await expect(api.me()).rejects.toThrow(/服务端错误日志/);
  });

  it("health 也连不上时，提示让人确认后端是否启动", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));

    await expect(api.me()).rejects.toThrow(/请确认后端已启动/);
  });
});
