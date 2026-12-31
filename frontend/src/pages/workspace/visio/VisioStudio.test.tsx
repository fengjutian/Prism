import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Routes, Route} from "react-router-dom";
import {it, expect, vi} from "vitest";
import {api} from "../../../api";
import * as client from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useWorkspace} from "../../../stores/workspace";
import {useChat} from "../../../stores/chat";
import type {Agent, Artifact} from "../../../types";
import VisioStudio from "./VisioStudio";

it("filters recent drawings and prepares an editable Visio request", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  const initial = useWorkspace.getState();
  const chat = useChat.getState();
  useWorkspace.setState({agents: [{id: "v", name: "Visio"} as Agent]});
  vi.spyOn(api, "artifacts").mockResolvedValue({
    items: [
      {id: "1", path: "out/a.VSDX", size_bytes: 42},
      {id: "2", path: "a.vsdx.zip"},
    ] as Artifact[],
    total: 2,
    limit: 200,
    offset: 0,
  });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  async function click(label: string) {
    const button = Array.from(document.querySelectorAll("button")).find((b) =>
      b.textContent?.includes(label),
    );
    expect(button, label).toBeDefined();
    await act(async () => button?.click());
  }
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryRouter>
            <Routes>
              <Route path="/" element={<VisioStudio />} />
              <Route path="/chat" element={<span>chat</span>} />
            </Routes>
          </MemoryRouter>
        </PreferencesProvider>,
      ),
    );
    expect(host.textContent).toContain("a.VSDX");
    expect(host.textContent).not.toContain(".zip");
    const fetchDrawing = vi.spyOn(client, "fetchArtifactBlob").mockRejectedValueOnce(new Error());
    expect(Array.from(host.querySelectorAll("table thead th"), (cell) => cell.textContent)).toEqual([
      "文件名",
      "创建时间",
      "大小",
      "操作",
    ]);
    const openDrawing = host.querySelector<HTMLButtonElement>("table tbody button");
    expect(openDrawing?.textContent).toContain("打开");
    await act(async () => openDrawing?.click());
    expect(fetchDrawing).toHaveBeenCalledWith("1");
    expect(host.textContent).toContain("加载图纸失败");
    await click("最近图纸");
    expect(host.textContent).toContain("a.VSDX");
    expect(api.artifacts).toHaveBeenCalledTimes(1);
    await click("模板中心");
    await click("泳道图");
    await click("在对话中继续");
    expect(useWorkspace.getState().activeAgentId).toBe("v");
    expect(useChat.getState().pendingPrompt).toContain("工单");
    expect(host.textContent).toContain("chat");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    useWorkspace.setState(initial);
    useChat.setState(chat);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
