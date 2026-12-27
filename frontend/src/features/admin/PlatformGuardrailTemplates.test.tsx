import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {PlatformGuardrailTemplates} from "./PlatformGuardrailTemplates";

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

const template = {
  id: "pii-redact",
  name: "PII 脱敏",
  description: "对手机号脱敏",
  version: 2,
  enabled: true,
  effective_enabled: true,
  is_builtin: true,
  policy_count: 3,
  policies: [],
  overridden: false,
  override_enabled: true,
  created_by: "system",
  created_at: "2027-01-01T00:00:00Z",
  updated_at: "2027-01-01T00:00:00Z",
};

describe("平台策略模板", () => {
  it("列出模板并查看版本历史", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(api, "guardrailTemplates").mockResolvedValue({templates: [template]});
    const versions = vi.spyOn(api, "guardrailTemplateVersions").mockResolvedValue([
      {
        id: "v2",
        template_id: "pii-redact",
        version: 2,
        name: "PII 脱敏",
        description: "二版",
        policies: [],
        created_by: "admin",
        created_at: "2027-01-02T00:00:00Z",
      },
    ]);
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    try {
      await act(async () => {
        root.render(
          <PreferencesProvider>
            <PlatformGuardrailTemplates onError={() => undefined} />
          </PreferencesProvider>,
        );
      });
      expect(host.textContent).toContain("PII 脱敏");
      expect(host.textContent).toContain("内置");
      const versionButton = Array.from(host.querySelectorAll<HTMLButtonElement>("button")).find(
        (button) => button.textContent === "版本",
      );
      await act(async () => versionButton?.click());
      expect(versions).toHaveBeenCalledWith("pii-redact");
      expect(document.body.textContent).toContain("版本历史");
    } finally {
      await act(async () => root.unmount());
      host.remove();
    }
  });
});
