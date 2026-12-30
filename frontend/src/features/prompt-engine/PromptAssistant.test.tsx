import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PromptAssistant} from "./PromptAssistant";
vi.mock("../../preferences/Preferences", () => ({usePreferences: () => ({t: (s: string) => s})}));
it("previews, applies, undoes and refuses stale drafts", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const apply = vi.fn();
  const render = (source: string) =>
    act(async () => {
      root.render(<PromptAssistant source={source} onApply={apply} />);
    });
  const button = (name: string) =>
    Array.from(document.querySelectorAll("button")).find((el) => el.textContent?.trim() === name)!;
  const click = (name: string) => act(async () => button(name).click());
  try {
    await render("投标书");
    await click("补全提示词");
    expect(apply).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("按招标条款");
    await click("应用所选");
    await render(apply.mock.calls[0][0]);
    await click("撤销补全");
    expect(apply).toHaveBeenLastCalledWith("投标书");
    await render("投标书");
    await click("补全提示词");
    await render("新草稿");
    expect(button("应用所选").disabled).toBe(true);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
