import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Route, Routes} from "react-router-dom";
import * as api from "../../../api";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import type {Me} from "../../../types";
import MindMapStudio from "./MindMapStudio";

it("downloads a JSON artifact and waits for confirmation before replacing the draft", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const before = useAuth.getState();
  useAuth.setState({me: {key_id: "map-import"} as Me});
  const download = vi
    .spyOn(api, "fetchArtifactBlob")
    .mockResolvedValue(
      new Blob([JSON.stringify({version: "1.0", root: {id: "r", text: "Launch", children: []}})]),
    );
  const el = document.createElement("div");
  const root = createRoot(el);
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryRouter initialEntries={["/office/mindmap/demo"]}>
            <Routes>
              <Route path="/office/mindmap/:artifactId?" element={<MindMapStudio />} />
            </Routes>
          </MemoryRouter>
        </PreferencesProvider>,
      ),
    );
    expect(download).toHaveBeenCalledWith("demo");
    expect(el.querySelector(".mm-hit")?.getAttribute("aria-label")).toBe("中心主题");
    await act(async () => el.querySelector<HTMLElement>(".mm-import button")?.click());
    expect(el.querySelector(".mm-hit")?.getAttribute("aria-label")).toBe("Launch");
  } finally {
    await act(async () => root.unmount());
    download.mockRestore();
    useAuth.setState(before);
    localStorage.removeItem("prism.mindmap.map-import");
    vi.unstubAllGlobals();
  }
});

it("edits, folds, undoes and restores a map for the signed-in account", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const before = useAuth.getState();
  useAuth.setState({me: {key_id: "map-test"} as Me});
  const el = document.createElement("div");
  const root = createRoot(el);
  const render = () =>
    act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryRouter>
            <MindMapStudio />
          </MemoryRouter>
        </PreferencesProvider>,
      ),
    );
  const click = async (text: string) => {
    const button = Array.from(el.querySelectorAll("button")).find((b) => b.textContent === text);
    expect(button, text).toBeDefined();
    await act(async () => button?.click());
  };
  const count = () => el.querySelectorAll(".mm-hit").length;
  try {
    await render();
    expect(count()).toBe(1);
    await click("添加子节点");
    expect(count()).toBe(2);
    await act(async () => el.querySelector<HTMLElement>(".mm-hit")?.click());
    await click("折叠分支");
    expect(count()).toBe(1);
    await click("展开分支");
    await click("撤销");
    expect(count()).toBe(1);
    await click("重做");
    expect(count()).toBe(2);
    await act(async () => root.render(null));
    await render();
    expect(count()).toBe(2);
  } finally {
    await act(async () => root.unmount());
    useAuth.setState(before);
    localStorage.removeItem("prism.mindmap.map-test");
    vi.unstubAllGlobals();
  }
});
