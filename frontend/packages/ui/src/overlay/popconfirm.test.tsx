import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Button} from "../form/button";
import {Popconfirm} from "./popconfirm";

it("anchors a decorative arrow to the confirmation popup without confirming on cancel", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const confirm = vi.fn();
  try {
    await act(async () => {
      root.render(
        <Popconfirm title="Delete?" onConfirm={confirm}>
          <Button>Delete</Button>
        </Popconfirm>,
      );
    });
    await act(async () => host.querySelector("button")?.click());
    const arrow = document.querySelector(".ui-popconfirm .ui-popconfirm-arrow");
    expect(arrow?.getAttribute("aria-hidden")).toBe("true");
    expect(["top", "bottom"]).toContain(arrow?.getAttribute("data-side"));
    await act(async () =>
      document.querySelector<HTMLButtonElement>(".ui-popconfirm-actions button")?.click(),
    );
    expect(confirm).not.toHaveBeenCalled();
    expect(document.querySelector(".ui-popconfirm")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
