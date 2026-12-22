import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {ManagedIndexPanel} from "./ManagedIndexPanel";

it("switches an index and reloads the active version", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const container = document.createElement("div");
  const root = createRoot(container);
  const item = {generation: 2, model: "local", active: false};
  const list = vi
    .spyOn(api, "managedVersions")
    .mockResolvedValueOnce([item])
    .mockResolvedValue([{...item, active: true}]);
  const activate = vi.spyOn(api, "activateManagedVersion").mockResolvedValue({generation: 2});
  const onError = vi.fn();
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <ManagedIndexPanel baseId="kb" onError={onError} />
        </PreferencesProvider>,
      ),
    );
    await act(async () => container.querySelector("button")?.click());
    expect(container.textContent).toContain("#2");
    await act(async () => container.querySelectorAll("button")[1]?.click());
    expect(activate).toHaveBeenCalledWith("kb", 2);
    expect(list).toHaveBeenCalledTimes(2);
    expect(container.querySelectorAll("button")).toHaveLength(1);
    expect(onError).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
