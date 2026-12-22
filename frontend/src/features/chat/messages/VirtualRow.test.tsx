import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {VirtualRow, nearestRow} from "./VirtualRow";

it("keeps offscreen anchors and mounts only visible message bodies", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  let toggle: (v: boolean) => void = () => {};
  const disconnect = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      callback: (items: unknown[]) => void;
      constructor(callback: (items: unknown[]) => void) {
        this.callback = callback;
      }
      observe(target: Element) {
        toggle = (isIntersecting) => this.callback([{target, isIntersecting}]);
      }
      unobserve() {}
      disconnect = disconnect;
    },
  );
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <VirtualRow anchor="p-a" initial={false}>
          body
        </VirtualRow>,
      ),
    );
    expect(host.textContent).toBe("");
    expect(nearestRow([{id: "a"}], "p", 10)).toBe("a");
    await act(async () => toggle(true));
    expect(host.textContent).toBe("body");
    await act(async () => toggle(false));
    expect(host.textContent).toBe("");
    expect(document.getElementById("p-a")).toBeTruthy();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
  expect(disconnect).toHaveBeenCalled();
});
