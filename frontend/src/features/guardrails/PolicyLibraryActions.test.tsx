import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {PolicyLibraryActions} from "./PolicyLibraryActions";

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

async function clickButton(label: string) {
  const button = Array.from(document.body.querySelectorAll<HTMLButtonElement>("button")).find(
    (item) => item.textContent === label,
  );
  expect(button, `button ${label}`).toBeDefined();
  await act(async () => {
    button?.click();
  });
}

async function renderActions(canManage = true) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const onChanged = vi.fn();
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <PreferencesProvider>
        <PolicyLibraryActions canManage={canManage} onChanged={onChanged} onError={() => undefined} />
      </PreferencesProvider>,
    );
  });
  return {host, root, onChanged};
}

describe("策略库操作", () => {
  it("应用平台模板后刷新策略", async () => {
    vi.spyOn(api, "guardrailTemplates").mockResolvedValue({
      templates: [
        {
          id: "pii-redact",
          name: "PII 脱敏",
          description: "对手机号脱敏",
          version: 1,
          enabled: true,
          effective_enabled: true,
          is_builtin: true,
          policy_count: 3,
          policies: [],
          overridden: false,
          override_enabled: true,
          created_by: "system",
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
      ],
    });
    const apply = vi
      .spyOn(api, "applyGuardrailTemplate")
      .mockResolvedValue({created: 3, skipped: [], template: "pii-redact"});
    const {host, root, onChanged} = await renderActions();
    try {
      await clickButton("策略模板");
      expect(document.body.textContent).toContain("PII 脱敏");
      await clickButton("应用模板");
      expect(apply).toHaveBeenCalledWith("pii-redact");
      expect(onChanged).toHaveBeenCalled();
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("导出后可导入策略文档", async () => {
    vi.spyOn(api, "guardrailExport").mockResolvedValue({
      format_version: 1,
      policies: [{name: "导出策略", direction: "input", action: "block", kind: "regex", rules: []}],
    });
    const importPolicies = vi
      .spyOn(api, "guardrailImport")
      .mockResolvedValue({created: 1, updated: 0, snapshot_version: 1});
    const {host, root, onChanged} = await renderActions();
    try {
      await clickButton("导入 / 导出");
      await clickButton("导出当前策略");
      const textarea = document.body.querySelector<HTMLTextAreaElement>("textarea");
      expect(textarea?.value).toContain('"format_version": 1');
      await clickButton("导入策略");
      expect(importPolicies).toHaveBeenCalledWith(
        expect.objectContaining({format_version: 1, policies: expect.any(Array)}),
      );
      expect(onChanged).toHaveBeenCalled();
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("创建快照请求当前策略", async () => {
    vi.spyOn(api, "guardrailSnapshots").mockResolvedValue([]);
    const create = vi.spyOn(api, "createGuardrailSnapshot").mockResolvedValue({
      id: "snap-1",
      version: 1,
      note: "",
      policy_count: 0,
      created_by: "",
      created_at: new Date().toISOString(),
    });
    const {host, root} = await renderActions();
    try {
      await clickButton("版本快照");
      expect(document.body.textContent).toContain("还没有快照。");
      await clickButton("创建快照");
      expect(create).toHaveBeenCalledWith("");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("只读角色不能导入、应用模板或创建快照", async () => {
    vi.spyOn(api, "guardrailTemplates").mockResolvedValue({templates: []});
    vi.spyOn(api, "guardrailSnapshots").mockResolvedValue([]);
    const {host, root} = await renderActions(false);
    try {
      await clickButton("策略模板");
      const apply = Array.from(document.body.querySelectorAll<HTMLButtonElement>("button")).find(
        (item) => item.textContent === "应用模板",
      );
      expect(apply).toBeUndefined();
      await clickButton("关闭");
      await clickButton("版本快照");
      const create = Array.from(document.body.querySelectorAll<HTMLButtonElement>("button")).find(
        (item) => item.textContent === "创建快照",
      );
      expect(create?.disabled).toBe(true);
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });

  it("支持从文件读取并下载 JSON", async () => {
    vi.spyOn(api, "guardrailExport").mockResolvedValue({format_version: 1, policies: []});
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:guardrails");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const {host, root} = await renderActions();
    try {
      await clickButton("导入 / 导出");
      await clickButton("导出当前策略");
      const textarea = document.body.querySelector<HTMLTextAreaElement>("textarea");
      expect(textarea?.value).toContain('"format_version": 1');
      await clickButton("下载 JSON");
      expect(createObjectURL).toHaveBeenCalled();
      expect(click).toHaveBeenCalled();

      const fileInput = document.body.querySelector<HTMLInputElement>('input[type="file"]');
      expect(fileInput).toBeDefined();
      const file = {name: "policies.json", size: 17, text: async () => '{"policies":[]}'};
      Object.defineProperty(fileInput, "files", {value: [file], configurable: true});
      await act(async () => {
        fileInput?.dispatchEvent(new Event("change", {bubbles: true}));
        await Promise.resolve();
      });
      expect(textarea?.value).toBe('{"policies":[]}');
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
  it("保存与清除模板覆盖", async () => {
    const template = {
      id: "pii-redact",
      name: "PII 脱敏",
      description: "对手机号脱敏",
      version: 2,
      enabled: true,
      effective_enabled: true,
      is_builtin: true,
      policy_count: 1,
      policies: [
        {
          name: "模板策略",
          direction: "input",
          action: "block",
          kind: "regex",
          rules: [{name: "x", pattern: "x"}],
        },
      ],
      overridden: false,
      override_enabled: true,
      created_by: "system",
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };
    vi.spyOn(api, "guardrailTemplates")
      .mockResolvedValueOnce({templates: [template]})
      .mockResolvedValue({templates: [{...template, overridden: true}]});
    const setOverride = vi
      .spyOn(api, "setGuardrailTemplateOverride")
      .mockResolvedValue({template_id: "pii-redact", enabled: true, policies: [], overridden: true});
    const removeOverride = vi
      .spyOn(api, "deleteGuardrailTemplateOverride")
      .mockResolvedValue({overridden: false, removed: true});
    const {host, root} = await renderActions();
    try {
      await clickButton("策略模板");
      await clickButton("覆盖");
      expect(document.body.textContent).toContain("覆盖模板「PII 脱敏」");
      await clickButton("保存覆盖");
      expect(setOverride).toHaveBeenCalledWith(
        "pii-redact",
        expect.objectContaining({enabled: true, policies: expect.any(Array)}),
      );
      await clickButton("覆盖");
      await clickButton("清除覆盖");
      expect(removeOverride).toHaveBeenCalledWith("pii-redact");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
});
