import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {useChat} from "../../../stores/chat";
import {ChatCanvas} from "./ChatCanvas";

vi.mock("../../../preferences/Preferences", () => ({
  usePreferences: () => ({
    language: "zh-CN",
    t: (text: string, ...values: unknown[]) =>
      text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])),
  }),
}));

it("follows streamed answers, preserves edits and quotes without sending", async () => {
  (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    useChat.setState({streamText: "initial", input: "draft"});
    await act(async () => root.render(<ChatCanvas messages={[]} close={vi.fn()} />));
    const area = host.querySelector("textarea")!;
    expect(area.value).toBe("initial");
    await act(async () => {
      useChat.setState({streamText: "more"});
    });
    expect(area.value).toBe("more");
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(area, "edited");
      area.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await act(async () => {
      useChat.setState({streamText: "final"});
    });
    expect(area.value).toBe("edited");
    await act(async () => {
      Array.from(host.querySelectorAll("button"))
        .find((b) => b.textContent === "引用到输入框")!
        .click();
    });
    expect(useChat.getState().input).toBe("draft\n\nedited");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    useChat.getState().reset();
  }
});
