import {act, useState} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {Modal} from "./modal";

function Host() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" id="trigger" onClick={() => setOpen(true)}>
        Open
      </button>
      <Modal open={open} title="Focus test" footer={null} onCancel={() => setOpen(false)}>
        <button type="button">Inside</button>
      </Modal>
    </>
  );
}

it("moves focus into the dialog and restores it to the trigger on close", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<Host />));
    const trigger = host.querySelector<HTMLButtonElement>("#trigger");
    trigger?.focus();
    await act(async () => trigger?.click());
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog?.contains(document.activeElement)).toBe(true);
    await act(async () => document.querySelector<HTMLButtonElement>(".ui-modal-close")?.click());
    expect(document.activeElement).toBe(trigger);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
