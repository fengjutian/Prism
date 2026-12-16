import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Tabs} from "./tabs";

it("marks the selected tab with the Base UI active attribute", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => {
      root.render(
        <Tabs
          defaultActiveKey="first"
          items={[
            {key: "first", label: "First", children: "First panel"},
            {key: "second", label: "Second", children: "Second panel"},
          ]}
        />,
      );
    });
    const [first, second] = host.querySelectorAll<HTMLButtonElement>(".ui-tabs-tab");
    expect(first.hasAttribute("data-active")).toBe(true);
    expect(second.hasAttribute("data-active")).toBe(false);

    await act(async () => second.click());

    expect(first.hasAttribute("data-active")).toBe(false);
    expect(second.hasAttribute("data-active")).toBe(true);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
