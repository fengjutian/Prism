import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Route, Routes} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {useChat} from "../../stores/chat";
import {TasksPage} from "./TasksPage";

it("仅显示非零预算并将所选任务带入对话", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  const root = createRoot(container);
  const template = {
    id: "market-research",
    title: "市场调研",
    description: "调研报告",
    prompt: "请调研市场",
    skills: [],
    budget: {searches: 12, images: 2, video_seconds: 0},
  };
  const previous = useChat.getState();
  vi.spyOn(api, "taskTemplates").mockResolvedValue({items: [template]});
  try {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/tasks"]}>
          <Routes>
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/chat" element={<div>对话页</div>} />
          </Routes>
        </MemoryRouter>,
      );
    });
    expect(container.textContent).toContain("搜索 12 次");
    expect(container.textContent).toContain("图片 2 张");
    expect(container.textContent).not.toContain("视频 0 秒");
    await act(async () => container.querySelector<HTMLElement>('[aria-label="开始：市场调研"]')?.click());
    expect(container.textContent).toBe("对话页");
    expect(useChat.getState()).toMatchObject({pendingTaskId: template.id, pendingPrompt: template.prompt});
  } finally {
    act(() => root.unmount());
    useChat.setState(previous);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
