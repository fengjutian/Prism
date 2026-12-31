import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Route, Routes} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent} from "../../../types";
import PPTStudio from "./PPTStudio";

it("opens the template gallery from recent presentations and edits slide order", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const list = vi.spyOn(api, "artifacts").mockResolvedValue({items: [], total: 0, limit: 50, offset: 0});
  const host = document.createElement("div");
  const root = createRoot(host);
  const click = async (label: string) =>
    act(async () => {
      const scope = document.querySelector(".ppt-gallery") ?? host;
      const button = Array.from(scope.querySelectorAll("button")).find(
        (b) => b.getAttribute("aria-label") === label || b.textContent?.startsWith(label),
      );
      expect(button).toBeTruthy();
      button?.click();
    });
  try {
    await act(async () =>
      root.render(
        <MemoryRouter>
          <PreferencesProvider>
            <PPTStudio />
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    expect(list).toHaveBeenCalledWith(expect.objectContaining({filename: ".pptx"}));
    expect(host.querySelector(".ws-home")).toBeTruthy();
    expect(host.querySelector("textarea")).toBeNull();
    const empty = host.querySelector('.ws-recent [role="status"]');
    expect(empty?.textContent).toBe("暂无演示文稿");
    expect(empty?.querySelector("svg")).toBeTruthy();
    await click("模板中心");
    await click("经营汇报");
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(4);
    await click("下一页");
    expect(host.querySelector(".ppt-frame .ppt-canvas")?.textContent).toContain("核心指标");
    expect(host.querySelectorAll(".ppt-mini")).toHaveLength(4);
    await click("大纲");
    expect(host.querySelector(".ppt-mini")).toBeNull();
    await act(async () => {
      const event = new Event("drop", {bubbles: true, cancelable: true});
      Object.defineProperty(event, "dataTransfer", {value: {getData: () => "1"}});
      host.querySelectorAll(".ppt-slides button")[3].dispatchEvent(event);
    });
    expect(host.querySelectorAll(".ppt-slides li")[3].textContent).toContain("核心指标");
    await click("撤销编辑");
    await click("从当前页放映");
    const show = document.querySelector(".ppt-show");
    expect(show?.textContent).toContain("核心指标");
    await act(async () => {
      show?.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowRight", bubbles: true}));
    });
    expect(show?.textContent).toContain("原因分析");
    await act(async () => {
      show?.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));
    });
    expect(document.querySelector(".ppt-show")).toBeNull();
    await click("上一页");
    const items = host.querySelectorAll(".ppt-slides button");
    await act(async () => {
      items[2].dispatchEvent(new MouseEvent("click", {shiftKey: true, bubbles: true}));
    });
    await click("删除选中页（2）");
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(2);
    await click("撤销编辑");
    await click("上一页");
    await click("上一页");
    await click("复制幻灯片");
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(5);
    await click("撤销编辑");
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(4);
    await click("重做编辑");
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(5);
    await click("下移");
    expect(host.querySelectorAll(".ppt-slides li")[1].textContent).toContain("核心指标");
    await click("删除幻灯片");
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(4);
    await click("最近的 PPT");
    await click("继续编辑草稿");
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(4);
  } finally {
    await act(async () => root.unmount());
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});

it("previews nonempty slides and hands the task to the deck expert for confirmation", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.spyOn(api, "artifacts").mockResolvedValue({items: [], limit: 50, offset: 0, total: 0});
  const previous = useWorkspace.getState();
  const chat = useChat.getState();
  const setActive = vi.fn();
  useWorkspace.setState({
    agents: [{id: "deck", name: "PPT 专家"} as Agent],
    loading: false,
    setActive,
    addToDock: vi.fn(),
  });
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <MemoryRouter initialEntries={[{pathname: "/office/ppt", state: {pptPrompt: "Intro\n\nSummary"}}]}>
          <PreferencesProvider>
            <Routes>
              <Route path="/office/ppt" element={<PPTStudio />} />
              <Route path="/chat" element={<div>chat</div>} />
            </Routes>
          </PreferencesProvider>
        </MemoryRouter>,
      ),
    );
    expect(host.querySelectorAll(".ppt-slides li")).toHaveLength(2);
    await act(async () =>
      Array.from(host.querySelectorAll("button"))
        .find((b) => b.textContent?.includes("在对话中确认生成"))
        ?.click(),
    );
    expect(setActive).toHaveBeenCalledWith("deck");
    expect(useChat.getState().pendingPrompt).toContain("Intro\nSummary");
    expect(useChat.getState().pendingTaskId).toBe("make-deck");
    expect(host.textContent).toBe("chat");
  } finally {
    await act(async () => root.unmount());
    useWorkspace.setState(previous);
    useChat.setState(chat);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
