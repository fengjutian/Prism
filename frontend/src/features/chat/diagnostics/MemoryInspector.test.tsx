import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {RunEvent} from "../../../types";
import {MemoryInspector} from "./MemoryInspector";

it.each([false, true])(
  "shows only aggregate memory metadata and preserves replay index (en=%s)",
  async (en) => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    localStorage.setItem("agent-platform.language", en ? "en" : "zh-CN");
    const host = document.createElement("div");
    const root = createRoot(host);
    const jump = vi.fn();
    const event = {id: "r", run_id: "r", seq: 5, type: "run.started", created_at: "", payload: {}};
    async function render(payload: Record<string, unknown>) {
      const events: RunEvent[] = [
        {...event, type: "context.trimmed"},
        {...event, payload},
      ];
      await act(async () =>
        root.render(
          <PreferencesProvider>
            <MemoryInspector events={events} jump={jump} />
          </PreferencesProvider>,
        ),
      );
    }
    try {
      const context = {system_parts_known: true, memory_chars: 417};
      await render({
        context,
        memory_trace: {
          status: "included",
          candidates: 16,
          excluded: 2,
          limited: 3,
          selected: 11,
          manual: true,
          text: "secret",
        },
      });
      expect(host.textContent).toContain("417");
      expect(host.textContent).toContain("11");
      expect(host.textContent).toContain(en ? "citations unknown" : "引用未知");
      expect(host.textContent).not.toContain("secret");
      await act(async () => host.querySelector("button")?.click());
      expect(jump).toHaveBeenCalledWith(1);
      await render({context});
      expect(host.textContent).toContain(en ? "details unknown" : "检索过程未知");
      expect(host.textContent).not.toContain(en ? "Candidates" : "候选");
      await render({context: {memory_chars: 0, system_parts_known: false}});
      expect(host.textContent).toBe("");
      await render({memory_trace: {status: "private"}});
      expect(host.textContent).toContain(en ? "skipped" : "跳过");
    } finally {
      await act(async () => root.unmount());
      localStorage.clear();
      vi.unstubAllGlobals();
    }
  },
);
