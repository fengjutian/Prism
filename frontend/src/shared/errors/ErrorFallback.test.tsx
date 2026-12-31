import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, useLocation} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../preferences/Preferences";
import {ErrorFallback} from "./ErrorFallback";

function Location() {
  return <output>{useLocation().pathname}</output>;
}

it.each([true, false])("recovers or navigates from the dinosaur fallback (compact=%s)", async (compact) => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const reset = vi.fn();
  try {
    await act(async () =>
      root.render(
        <MemoryRouter initialEntries={["/agents"]}>
          <PreferencesProvider>
            <ErrorFallback compact={compact} onReset={reset} />
            <Location />
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    expect(host.querySelector("img")?.alt).toBe("");
    expect(host.querySelector('[role="alert"] h2')?.textContent).toBeTruthy();
    const [retry, chat] = host.querySelectorAll("button");
    await act(async () => retry.click());
    expect(reset).toHaveBeenCalledTimes(1);
    expect(host.querySelector("output")?.textContent).toBe("/agents");
    await act(async () => chat.click());
    expect(reset).toHaveBeenCalledTimes(2);
    expect(host.querySelector("output")?.textContent).toBe("/chat");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
