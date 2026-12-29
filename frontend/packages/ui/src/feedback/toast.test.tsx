import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Button} from "../form/button";
import {App, UIApp} from "./app";
import {notification, toast} from "./toast";

function Consumer() {
  const {message} = App.useApp();
  return <Button onClick={() => message.success("Already added")}>Add</Button>;
}

it("groups repeated messages at the bottom and respects explicit placement", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <UIApp>
          <Consumer />
        </UIApp>,
      ),
    );
    await act(async () => {
      host.querySelector("button")?.click();
    });
    await act(async () => {
      host.querySelector("button")?.click();
    });
    const stack = document.querySelector(".ui-toast-bottom-right");
    expect(stack?.querySelectorAll(".ui-toast")).toHaveLength(1);
    expect(stack?.querySelector(".ui-toast-description")?.textContent).toBe("Already added");
    await act(async () => {
      toast.warning("Already added");
      notification.open({description: "Pinned", placement: "top-left"});
    });
    expect(stack?.querySelectorAll(".ui-toast")).toHaveLength(2);
    expect(document.querySelector(".ui-toast-top-left")?.textContent).toBe("Pinned");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
