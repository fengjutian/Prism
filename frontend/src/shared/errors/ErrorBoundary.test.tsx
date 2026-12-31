import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {ErrorBoundary} from "./ErrorBoundary";

it("shows its fallback and recovers after reset", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
  let broken = true;
  function MaybeBroken() {
    if (broken) throw new Error("boom");
    return <div>Recovered</div>;
  }
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <ErrorBoundary
          fallback={(reset) => (
            <button
              type="button"
              onClick={() => {
                broken = false;
                reset();
              }}
            >
              Retry
            </button>
          )}
        >
          <MaybeBroken />
        </ErrorBoundary>,
      ),
    );
    expect(host.textContent).toContain("Retry");
    await act(async () => host.querySelector("button")?.click());
    expect(host.textContent).toContain("Recovered");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    consoleError.mockRestore();
    vi.unstubAllGlobals();
  }
});
