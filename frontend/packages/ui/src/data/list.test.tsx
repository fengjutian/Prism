import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Button} from "../form/button";
import {List} from "./list";

it("activates a clickable list item with Enter and ignores action clicks", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const activate = vi.fn();
  const action = vi.fn();
  try {
    await act(async () => {
      root.render(
        <List
          dataSource={["item"]}
          renderItem={(item) => (
            <List.Item
              onClick={activate}
              actions={[
                <Button key="action" onClick={action}>
                  Action
                </Button>,
              ]}
            >
              {item}
            </List.Item>
          )}
        />,
      );
    });
    const item = host.querySelector<HTMLElement>(".ui-list-item");
    expect(item?.getAttribute("role")).toBe("button");
    expect(item?.tabIndex).toBe(0);
    await act(async () => {
      item?.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}));
    });
    expect(activate).toHaveBeenCalledOnce();
    await act(async () => host.querySelector<HTMLButtonElement>(".ui-list-item-actions button")?.click());
    expect(action).toHaveBeenCalledOnce();
    expect(activate).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
