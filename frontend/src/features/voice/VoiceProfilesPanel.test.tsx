import {act} from "react";
import {createRoot} from "react-dom/client";
import {beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../../api";
import type {VoiceProfile} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {VoiceProfilesPanel} from "./VoiceProfilesPanel";

function profile(overrides: Partial<VoiceProfile> = {}): VoiceProfile {
  return {
    id: "voice-1",
    name: "温暖女声",
    provider_voice: "alloy",
    description: "",
    language: "zh",
    is_default: true,
    ...overrides,
  };
}

async function mount() {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <PreferencesProvider>
        <VoiceProfilesPanel />
      </PreferencesProvider>,
    ),
  );
  return {host, root};
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

describe("语音音色面板", () => {
  it("没有音色时显示空状态，新增表单始终可用", async () => {
    vi.spyOn(api, "voiceProfiles").mockResolvedValue([]);
    const {host, root} = await mount();
    try {
      expect(host.textContent).toContain("新建音色");
      expect(host.textContent).toContain("名称");
      expect(host.textContent).toContain("provider voice");
      expect(host.textContent).toContain("语言");
      expect(host.textContent).toContain("还没有自定义音色，将使用服务端默认音色。");
      const add = Array.from(host.querySelectorAll("button")).find(
        (button) => button.textContent?.trim() === "添加音色",
      );
      expect(add?.disabled).toBe(true);
    } finally {
      await act(async () => root.unmount());
      host.remove();
      vi.restoreAllMocks();
    }
  });

  it("列出声色并允许把普通音色设为默认", async () => {
    const warm = profile();
    const calm = profile({
      id: "voice-2",
      name: "沉稳男声",
      provider_voice: "onyx",
      language: "en",
      is_default: false,
    });
    vi.spyOn(api, "voiceProfiles").mockResolvedValue([warm, calm]);
    const update = vi.spyOn(api, "updateVoiceProfile").mockResolvedValue({...calm, is_default: true});
    const {host, root} = await mount();
    try {
      expect(host.textContent).toContain("温暖女声");
      expect(host.textContent).toContain("沉稳男声");
      expect(host.textContent).toContain("onyx");
      expect(host.textContent).toContain("默认");
      const setDefault = Array.from(host.querySelectorAll("button")).find(
        (button) => button.textContent?.trim() === "设为默认",
      );
      await act(async () => setDefault?.click());
      expect(update).toHaveBeenCalledWith(calm.id, {is_default: true});
    } finally {
      await act(async () => root.unmount());
      host.remove();
      vi.restoreAllMocks();
    }
  });
});
