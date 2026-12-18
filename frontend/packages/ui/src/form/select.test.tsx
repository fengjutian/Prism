import {act} from "react";
import {createRoot, type Root} from "react-dom/client";
import {afterEach, beforeEach, describe, expect, it} from "vitest";
import {Select} from "./select";

let root: Root | null = null;

async function mount(ui: React.ReactNode) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(ui);
  });
  return container;
}

describe("Select", () => {
  beforeEach(() => {
    (globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean}).IS_REACT_ACT_ENVIRONMENT = true;
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    document.body.innerHTML = "";
  });

  it("defaults to the small size", async () => {
    const container = await mount(
      <Select options={[{label: "Default", value: "default"}]} value="default" />,
    );
    expect(container.querySelector(".ui-select-trigger")?.className).toContain("ui-select-small");
  });

  it("allows callers to override the size", async () => {
    const container = await mount(
      <Select size="middle" options={[{label: "Default", value: "default"}]} value="default" />,
    );
    expect(container.querySelector(".ui-select-trigger")?.className).toContain("ui-select-middle");
  });
});
