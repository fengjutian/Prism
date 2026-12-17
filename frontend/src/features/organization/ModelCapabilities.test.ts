import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {createElement} from "react";
import {act} from "react";
import {createRoot} from "react-dom/client";
import type {Root} from "react-dom/client";
import {
  buildCapabilityPayload,
  buildProviderSavePayload,
  capabilityDraftFromProvider,
  CAPABILITY_ADAPTERS,
  CAPABILITY_MODES,
  emptyCapabilityDraft,
  ModelCapabilitiesEditor,
  normalizeCapabilities,
  presetCapabilityDraft,
} from "./ModelCapabilitiesEditor";
import type {CapabilityDraft} from "./ModelCapabilitiesEditor";
import type {ProviderPreset} from "../../types";

vi.mock("../../api", () => ({
  ApiError: class extends Error {
    status = 0;
  },
  api: {
    preferences: vi.fn(async () => ({preferences: {}})),
    savePreferences: vi.fn(async () => ({preferences: {}})),
  },
  readCsrfToken: () => "",
  tokenStore: {get: () => "", set: () => undefined},
}));

import {PreferencesProvider} from "../../preferences/Preferences";

const CAPABILITY_FIELDS = ["vision", "embedding", "rerank", "max_input_tokens", "adapter", "mode", "effort"];
const BLOCK_FIELDS = ["version", "default", "models"];

const input = {name: "demo", base_url: "https://api.example.com", enabled: false, models: ["m1"]};

function preset(overrides: Partial<ProviderPreset> = {}): ProviderPreset {
  return {
    id: "demo",
    name: "Demo",
    base_url: "https://api.example.com",
    kind: "openai_compatible",
    protocol: "openai_chat_completions",
    auth_style: "bearer",
    models: ["m1"],
    capabilities: {vision: false, embedding: false, rerank: false, adapter: null, mode: "auto", effort: null},
    reasoning: {adapter: null, modes: [], efforts: []},
    ...overrides,
  };
}

describe("能力草稿 → 保存请求", () => {
  it("用户没改能力时，保存请求里没有 capabilities 键", () => {
    const draft = emptyCapabilityDraft();
    expect(buildCapabilityPayload(draft)).toBeUndefined();

    const payload = buildProviderSavePayload(input, draft);
    expect(Object.keys(payload)).not.toContain("capabilities");
    expect("capabilities" in payload).toBe(false);
  });

  it("打开已有供应商但没动能力时，同样不发 capabilities", () => {
    const draft = capabilityDraftFromProvider({
      version: 1,
      default: {
        vision: true,
        embedding: false,
        rerank: false,
        adapter: "thinking",
        mode: "enabled",
        effort: "high",
      },
      models: {
        m1: {vision: false, embedding: false, rerank: false, adapter: null, mode: "auto", effort: null},
      },
    });
    expect(draft.dirty).toBe(false);
    const payload = buildProviderSavePayload(input, draft);
    expect("capabilities" in payload).toBe(false);
  });

  it("改过能力时，capabilities 只含 version/default/models 与合法字段", () => {
    const draft = emptyCapabilityDraft();
    const changed = {
      ...draft,
      dirty: true,
      default: normalizeCapabilities({vision: true, adapter: "thinking", mode: "enabled", effort: "high"}),
      models: {m1: normalizeCapabilities({embedding: true, mode: "disabled"})},
    };
    const block = buildCapabilityPayload(changed);
    expect(block).toBeDefined();
    expect(Object.keys(block!).sort()).toEqual([...BLOCK_FIELDS].sort());

    for (const value of [block!.default!, block!.models!.m1]) {
      expect(Object.keys(value).sort()).toEqual([...CAPABILITY_FIELDS].sort());
      for (const key of Object.keys(value)) expect(CAPABILITY_FIELDS).toContain(key);
    }

    const payload = buildProviderSavePayload(input, changed);
    expect("capabilities" in payload).toBe(true);
    expect(Object.keys(payload.capabilities!).sort()).toEqual([...BLOCK_FIELDS].sort());
  });

  it("adapter 只发 7 个合法值之一，非法值回落成 null", () => {
    for (const adapter of CAPABILITY_ADAPTERS) {
      const block = buildCapabilityPayload({
        dirty: true,
        default: normalizeCapabilities({adapter}),
        models: {},
      });
      expect(block?.default?.adapter).toBe(adapter);
      expect(CAPABILITY_ADAPTERS).toContain(block?.default?.adapter);
    }
    const invalid = buildCapabilityPayload({
      dirty: true,
      default: normalizeCapabilities({adapter: "self_made" as never}),
      models: {},
    });
    expect(invalid?.default?.adapter).toBeNull();
  });

  it("mode 只发 auto/enabled/disabled，非法值回落成 auto", () => {
    for (const mode of CAPABILITY_MODES) {
      const block = buildCapabilityPayload({dirty: true, default: normalizeCapabilities({mode}), models: {}});
      expect(block?.default?.mode).toBe(mode);
      expect(CAPABILITY_MODES).toContain(block?.default?.mode);
    }
    const invalid = buildCapabilityPayload({
      dirty: true,
      default: normalizeCapabilities({mode: "maybe" as never}),
      models: {},
    });
    expect(invalid?.default?.mode).toBe("auto");
  });

  it("空 effort 变成 null（后端 effort 有 min_length=1）", () => {
    const block = buildCapabilityPayload({
      dirty: true,
      default: normalizeCapabilities({effort: "  "}),
      models: {},
    });
    expect(block?.default?.effort).toBeNull();
  });

  it("max_input_tokens 只保留正整数，空值/非法值落成 null", () => {
    const block = buildCapabilityPayload({
      dirty: true,
      default: normalizeCapabilities({max_input_tokens: 128000}),
      models: {
        good: normalizeCapabilities({max_input_tokens: 4096.8}),
        bad: normalizeCapabilities({max_input_tokens: -1}),
      },
    });
    expect(block?.default?.max_input_tokens).toBe(128000);
    expect(block?.models?.good?.max_input_tokens).toBe(4096);
    expect(block?.models?.bad?.max_input_tokens).toBeNull();
  });

  it("预设的能力与推理适配器合成草稿初值", () => {
    const draft = presetCapabilityDraft(
      preset({
        capabilities: {
          vision: false,
          embedding: false,
          rerank: false,
          adapter: null,
          mode: "auto",
          effort: null,
        },
        reasoning: {adapter: "dashscope", modes: ["auto", "enabled", "disabled"], efforts: ["1024", "8192"]},
      }),
    );
    expect(draft.dirty).toBe(true);
    expect(draft.default?.adapter).toBe("dashscope");
    expect(draft.default?.mode).toBe("auto");
  });

  it("预设没带能力时保持未改动，保存时不会多发配置", () => {
    const draft = presetCapabilityDraft(preset());
    expect(draft.dirty).toBe(false);
    expect("capabilities" in buildProviderSavePayload(input, draft)).toBe(false);
  });
});

const roots: Root[] = [];

async function renderEditor(draft: CapabilityDraft): Promise<string> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  await act(async () => {
    root.render(
      createElement(
        PreferencesProvider,
        null,
        createElement(ModelCapabilitiesEditor, {
          draft,
          onChange: () => undefined,
          models: ["m1"],
          effortHints: {dashscope: ["1024", "8192"]},
        }),
      ),
    );
  });
  return container.innerHTML;
}

beforeEach(() => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  localStorage.setItem("agent-platform.theme", "light");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount());
  document.body.innerHTML = "";
});

describe("能力配置界面", () => {
  it("渲染默认能力、模型覆盖与提示文案", async () => {
    const html = await renderEditor({
      dirty: true,
      default: normalizeCapabilities({vision: true, adapter: "dashscope", effort: "1024"}),
      models: {},
    });
    expect(html).toContain("能力配置");
    expect(html).toContain("视觉输入");
    expect(html).toContain("推理适配器");
    expect(html).toContain("推理模式");
    expect(html).toContain("推理档位");
    expect(html).toContain("按模型覆盖");
    // 下拉里的适配器是后端认得的合法值（不是自造名字）。
    expect(html).toContain("dashscope");
    expect(html).not.toContain("self_made");
  });
});
