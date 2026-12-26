import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Button} from "./button";
import {Upload} from "./upload";

it("reuses a button child as the upload trigger without nesting buttons", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const onTrigger = vi.fn();
  try {
    await act(async () => {
      root.render(
        <Upload>
          <Button onClick={onTrigger}>Upload</Button>
        </Upload>,
      );
    });
    expect(host.querySelectorAll("button")).toHaveLength(1);
    const input = host.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).not.toBeNull();
    if (!input) throw new Error("upload input is missing");
    const openPicker = vi.spyOn(input, "click");
    await act(async () => host.querySelector<HTMLButtonElement>("button")?.click());
    expect(onTrigger).toHaveBeenCalledOnce();
    expect(openPicker).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
