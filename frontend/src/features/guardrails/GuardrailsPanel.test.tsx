import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {api} from "../../api";
import * as transport from "../../client/transport";
import {PreferencesProvider} from "../../preferences/Preferences";
import {GuardrailsPanel} from "./GuardrailsPanel";
import {ScopeEditor} from "./TaskScopePanel";
import {SimulationPanel} from "./SimulationPanel";

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("内容审核面板", () => {
  it("模拟展示相似度和预计动作，清空后移除结果", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const request = vi.spyOn(transport, "request").mockResolvedValue({
      threshold: 0.75,
      action: "log",
      hits: [{policy: "semantic", rule: "semantic.authority", action: "log"}],
      semantic: {
        status: "ready",
        score: 0.86,
        safe_score: 0.31,
        matched: true,
        category: "authority",
        sampled: true,
      },
    });
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <SimulationPanel sources={{knowledge: "知识片段"}} />
          </PreferencesProvider>,
        );
      });
      const field = container.querySelector("textarea");
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(
          field,
          "测试文本内容",
        );
        field?.dispatchEvent(new Event("input", {bubbles: true}));
      });
      await act(async () => {
        Array.from(container.querySelectorAll("button"))
          .find((b) => b.textContent === "运行模拟")
          ?.click();
      });
      expect(request).toHaveBeenCalledWith("/guardrails/simulate", {
        method: "POST",
        body: JSON.stringify({text: "测试文本内容", direction: "knowledge", level: "L1"}),
      });
      expect(container.textContent).toContain("0.860");
      expect(container.textContent).toContain("权限诱导");
      expect(container.textContent).toContain("长文本已分段抽样");
      await act(async () => {
        Array.from(container.querySelectorAll("button"))
          .find((b) => b.textContent === "清空")
          ?.click();
      });
      expect(field?.value).toBe("");
      expect(container.textContent).not.toContain("0.860");
    } finally {
      act(() => root.unmount());
      container.remove();
    }
  });
  it.each(["readonly", "changed", "save"])("会话授权 %s", async (scenario) => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const request = vi
      .spyOn(transport, "request")
      .mockResolvedValueOnce({task_scope: null, turns: 1})
      .mockResolvedValueOnce({task_scope: scenario === "changed" ? {} : null, turns: 4})
      .mockResolvedValueOnce({task_scope: {}, turns: 4});
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <ScopeEditor id="chat" canEdit={scenario !== "readonly"} onError={vi.fn()} />
          </PreferencesProvider>,
        );
      });
      const field = container.querySelector("textarea");
      expect(field?.value).toBe("null");
      if (scenario === "readonly") {
        expect(field?.readOnly).toBe(true);
        expect(container.textContent).not.toContain("保存授权");
        return;
      }
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(field, "{}");
        field?.dispatchEvent(new Event("input", {bubbles: true}));
      });
      await act(async () => {
        container.querySelector("button")?.click();
      });
      if (scenario === "changed") {
        expect(container.textContent).toContain("已被其他人修改");
        expect(request).toHaveBeenCalledTimes(2);
      } else {
        expect(request).toHaveBeenLastCalledWith("/conversations/chat/controls", {
          method: "PUT",
          body: JSON.stringify({task_scope: {}, turns: 4}),
        });
        expect(container.textContent).toContain("已保存");
      }
    } finally {
      act(() => root.unmount());
      container.remove();
    }
  });
  it("渲染安全概览、策略与事件", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(api, "guardrailPolicies").mockResolvedValue([]);
    vi.spyOn(api, "guardrailEvents").mockResolvedValue({items: []});
    vi.spyOn(transport, "request").mockResolvedValue({
      days: 7,
      total: 0,
      risk: {high: 0, medium: 0, low: 0},
      directions: {},
      injection_mode: "enforce",
      policies_enabled: false,
      audit_enabled: true,
    });
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <GuardrailsPanel canManage onError={() => undefined} />
          </PreferencesProvider>,
        );
      });
      expect(host.textContent).toContain("安全概览");
      expect(host.textContent).toContain("审核策略");
      expect(host.textContent).toContain("命中事件");
      const tab = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
        (el) => el.textContent === "命中事件",
      );
      expect(tab).toBeDefined();
      await act(async () => tab?.click());
      expect(host.textContent).toContain("只记录规则名");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("统计请求失败后可刷新，点击来源只加载对应事件", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(api, "guardrailPolicies").mockResolvedValue([]);
    const events = vi.spyOn(api, "guardrailEvents").mockResolvedValue({items: []});
    const stats = vi
      .spyOn(transport, "request")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue({
        days: 7,
        total: 8,
        risk: {high: 7, medium: 1, low: 0},
        directions: {mem_write: 8},
        injection_mode: "enforce",
        policies_enabled: false,
        audit_enabled: true,
      });
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <GuardrailsPanel canManage={false} onError={vi.fn()} />
          </PreferencesProvider>,
        );
      });
      expect(container.textContent).toContain("安全统计加载失败");
      expect(stats).toHaveBeenCalledWith("/guardrails/stats?days=7");
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".security-toolbar button:last-child")?.click();
      });
      expect(container.textContent).toContain("执行拦截");
      expect(container.querySelector('[data-level="high"] strong')?.textContent).toBe("7");
      await act(async () => {
        container.querySelector<HTMLButtonElement>(".security-source button")?.click();
      });
      expect(events).toHaveBeenCalledWith(100, "mem_write");
    } finally {
      act(() => root.unmount());
      container.remove();
    }
  });

  it("只读角色看到权限说明，且没有新建按钮", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(api, "guardrailPolicies").mockResolvedValue([]);
    vi.spyOn(transport, "request").mockResolvedValue({
      days: 7,
      total: 0,
      risk: {high: 0, medium: 0, low: 0},
      directions: {},
      injection_mode: "enforce",
      policies_enabled: false,
      audit_enabled: true,
    });
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <GuardrailsPanel canManage={false} onError={() => undefined} />
          </PreferencesProvider>,
        );
      });
      const tab = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
        (el) => el.textContent === "审核策略",
      );
      expect(tab).toBeDefined();
      await act(async () => tab?.click());
      expect(host.textContent).toContain("只能查看策略");
      expect(host.textContent).not.toContain("新建策略");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("输出方向的模拟可携带问题与证据", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const request = vi.spyOn(transport, "request").mockResolvedValue({
      threshold: 0.75,
      action: "pass",
      hits: [],
      semantic: null,
    });
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <SimulationPanel sources={{output: "输出"}} initialDirection="output" />
          </PreferencesProvider>,
        );
      });
      const textareas = container.querySelectorAll<HTMLTextAreaElement>("textarea");
      expect(textareas).toHaveLength(2);
      const question = container.querySelector<HTMLInputElement>(
        'input[placeholder="用户问题，例如：什么时候交付？"]',
      );
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(
          question,
          "什么时候交付？",
        );
        question?.dispatchEvent(new Event("input", {bubbles: true}));
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(
          textareas[0],
          "下月交付",
        );
        textareas[0]?.dispatchEvent(new Event("input", {bubbles: true}));
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(
          textareas[1],
          '{"K1":"仍在开发"}',
        );
        textareas[1]?.dispatchEvent(new Event("input", {bubbles: true}));
      });
      await act(async () => {
        Array.from(container.querySelectorAll("button"))
          .find((b) => b.textContent === "运行模拟")
          ?.click();
      });
      expect(request).toHaveBeenCalledWith("/guardrails/simulate", {
        method: "POST",
        body: JSON.stringify({
          text: "下月交付",
          direction: "output",
          level: "L1",
          question: "什么时候交付？",
          evidence: {K1: "仍在开发"},
        }),
      });
    } finally {
      await act(async () => root.unmount());
      container.remove();
    }
  });

  it("编辑模型策略时回填分类与最大字符数", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const policy = {
      id: "policy-model",
      name: "模型策略",
      direction: "output",
      action: "block",
      kind: "model",
      rules: [],
      config: {
        prompt: "判断输出是否违规。",
        categories: [{name: "辱骂", description: "针对个人的侮辱"}],
        max_chars: 4000,
      },
      model: "guard-model",
      timeout_seconds: 10,
      failure_policy: "fail_closed",
      enabled: true,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    };
    vi.spyOn(api, "guardrailPolicies").mockResolvedValue([policy]);
    vi.spyOn(api, "guardrailEvents").mockResolvedValue({items: []});
    const update = vi.spyOn(api, "updateGuardrailPolicy").mockResolvedValue(policy);
    vi.spyOn(transport, "request").mockResolvedValue({
      days: 7,
      total: 0,
      risk: {high: 0, medium: 0, low: 0},
      directions: {},
      injection_mode: "enforce",
      policies_enabled: true,
      audit_enabled: true,
    });
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <GuardrailsPanel canManage onError={() => undefined} />
          </PreferencesProvider>,
        );
      });
      const tab = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]')).find(
        (element) => element.textContent === "审核策略",
      );
      await act(async () => tab?.click());
      const edit = Array.from(host.querySelectorAll<HTMLButtonElement>("button")).find(
        (button) => button.textContent === "编辑",
      );
      expect(edit).toBeDefined();
      await act(async () => edit?.click());
      expect(document.body.textContent).toContain("分类（JSON 数组）");
      expect(document.body.textContent).toContain("最大字符数");
      const categories = Array.from(document.body.querySelectorAll<HTMLTextAreaElement>("textarea")).find(
        (field) => field.value.includes("辱骂"),
      );
      expect(categories?.value).toContain("辱骂");
      const maxChars = Array.from(document.body.querySelectorAll<HTMLInputElement>("input")).find(
        (field) => field.value === "4000",
      );
      expect(maxChars).toBeDefined();
      const save = Array.from(document.body.querySelectorAll<HTMLButtonElement>("button")).find(
        (button) => button.textContent === "保存",
      );
      await act(async () => save?.click());
      expect(update).toHaveBeenCalledWith(
        "policy-model",
        expect.objectContaining({
          name: "模型策略",
          config: expect.objectContaining({
            prompt: "判断输出是否违规。",
            max_chars: 4000,
            categories: [{name: "辱骂", description: "针对个人的侮辱"}],
          }),
        }),
      );
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
});
