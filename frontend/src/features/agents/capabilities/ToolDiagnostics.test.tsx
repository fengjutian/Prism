// @vitest-environment jsdom
import {act, useState} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";

import type {CapabilityPatch} from "./AgentCapabilities";
import {ToolDiagnostics} from "./ToolDiagnostics";

vi.mock("../../../preferences/Preferences", () => ({usePreferences: () => ({t: (s: string) => s})}));

it("stages a reviewed version only after confirmation and can discard it", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const change = vi.fn();
  function Editor() {
    const [draft, set] = useState<CapabilityPatch>({});
    return (
      <ToolDiagnostics
        agent={{
          id: "a",
          tool_scope: "allowlist",
          tool_names: [],
          name: "agent",
          description: null,
          system_prompt: "",
          model: "test",
          supports_image_input: false,
          skill_names: [],
          created_at: "",
          updated_at: "",
        }}
        tools={[]}
        input={{mode: "review"}}
        initial={{
          current_version: "v1",
          version: "v2",
          revision: "1234567890abcdef",
          packages: {},
          labels: {},
          invalid: false,
          missing_packages: [],
          next: ["echo"],
          added: ["echo"],
          removed: [],
          limit: 100,
          record: {mode: "review", packages: [], excluded: [], manual: []},
        }}
        draft={draft}
        apply={(patch) => {
          change(patch);
          set(patch);
        }}
        reload={vi.fn()}
        onError={vi.fn()}
        disabled={false}
      />
    );
  }
  const click = async (label: string) => {
    const control = Array.from(host.querySelectorAll("button")).find((el) => el.textContent?.includes(label));
    expect(control).toBeDefined();
    await act(async () => {
      control?.click();
    });
  };
  try {
    await act(async () => root.render(<Editor />));
    expect(change).not.toHaveBeenCalled();
    await click("确认差异并加入草稿");
    expect(change).toHaveBeenCalledWith({
      tool_sync: {revision: "1234567890abcdef", mode: "review"},
      tool_names: ["echo"],
    });
    await click("撤销草稿中的工具同步");
    expect(change).toHaveBeenLastCalledWith({tool_sync: undefined, tool_names: undefined});
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
