import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Drawer} from "./drawer";
it("returns focus to the requested target after closing", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const target = document.body.appendChild(document.createElement("button"));
  const root = createRoot(host);
  const view = (open: boolean) => (
    <Drawer open={open} title="Files" finalFocus={() => target}>
      Files
    </Drawer>
  );
  try {
    await act(async () => root.render(view(true)));
    await act(async () => root.render(view(false)));
    await vi.waitFor(() => expect(document.activeElement).toBe(target));
  } finally {
    await act(async () => root.unmount());
    host.remove();
    target.remove();
    vi.unstubAllGlobals();
  }
});
