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

it("mounts lazy panels on first activation and keeps them afterwards", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => {
      root.render(
        <Tabs
          lazy
          defaultActiveKey="first"
          items={[
            {key: "first", label: "First", children: "First panel"},
            {key: "second", label: "Second", children: "Second panel"},
          ]}
        />,
      );
    });
    expect(host.textContent).toContain("First panel");
    expect(host.textContent).not.toContain("Second panel");

    const [, second] = host.querySelectorAll<HTMLButtonElement>(".ui-tabs-tab");
    await act(async () => second.click());
    expect(host.textContent).toContain("Second panel");

    const [first] = host.querySelectorAll<HTMLButtonElement>(".ui-tabs-tab");
    await act(async () => first.click());
    expect(host.textContent).toContain("Second panel");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});

it("applies the compact size class for small tabs", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => {
      root.render(
        <Tabs
          size="small"
          items={[
            {key: "first", label: "First", children: "First panel"},
            {key: "second", label: "Second", children: "Second panel"},
          ]}
        />,
      );
    });
    expect(host.querySelector(".ui-tabs.ui-tabs-small")).not.toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
