import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {FilePicker} from "./filePicker";

it("lets a custom trigger open the hidden file input", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const click = vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(() => undefined);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <FilePicker
          trigger={(open) => (
            <button type="button" onClick={open}>
              Choose package
            </button>
          )}
          onFiles={() => undefined}
        />,
      ),
    );
    await act(async () => host.querySelector("button")?.click());
    expect(click).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    click.mockRestore();
    vi.unstubAllGlobals();
  }
});
