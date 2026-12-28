import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../../api";
import type {Conversation} from "../../../types";
import {SmartTask} from "./SmartTask";

vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));

it.each([false, true])("only suggests a different model (existing chat: %s)", async (existing) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const model = "local:deepseek:deepseek-flash";
  vi.spyOn(api, "enabledModels").mockResolvedValue({models: [model]} as Awaited<
    ReturnType<typeof api.enabledModels>
  >);
  const host = document.createElement("div");
  const root = createRoot(host);
  const changeModel = vi.fn();
  const render = (currentModel: string) =>
    act(async () => {
      root.render(
        <SmartTask
          conversation={existing ? ({id: "c", model: null} as Conversation) : undefined}
          active="a"
          currentModel={currentModel}
          input="你好"
          mode="plan"
          messages={[]}
          disabled={false}
          changeMode={vi.fn()}
          changeModel={changeModel}
        />,
      );
    });
  try {
    await render(model);
    await act(async () => host.querySelector<HTMLButtonElement>(".route-toggle")!.click());
    expect(host.textContent?.trim()).toBe("智能路由 · 简单问答");
    await render("other");
    await act(async () => host.querySelector<HTMLButtonElement>(`[title="${model}"]`)!.click());
    expect(changeModel).toHaveBeenCalledWith(model);
    await render(model);
    expect(host.textContent).not.toContain(model);
  } finally {
    await act(async () => root.unmount());
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
