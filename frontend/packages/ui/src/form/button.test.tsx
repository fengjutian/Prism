import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Button} from "./button";

it("keeps visual variants independent of native submit behavior", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
  try {
    await act(async () => {
      root.render(
        <form onSubmit={onSubmit}>
          <Button type="primary">Preview</Button>
          <Button variant="primary" htmlType="submit">
            Save
          </Button>
          <Button htmlType="submit" loading>
            Saving
          </Button>
        </form>,
      );
    });
    const [preview, save, saving] = host.querySelectorAll("button");
    expect(preview.classList.contains("ui-button-primary")).toBe(true);
    preview.click();
    expect(onSubmit).not.toHaveBeenCalled();
    expect(saving.disabled).toBe(true);
    saving.click();
    expect(onSubmit).not.toHaveBeenCalled();
    save.click();
    expect(onSubmit).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
