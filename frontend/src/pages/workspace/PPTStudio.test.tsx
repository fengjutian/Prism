import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter, Route, Routes} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import {PreferencesProvider} from "../../preferences/Preferences";
import {useChat} from "../../stores/chat";
import {useWorkspace} from "../../stores/workspace";
import type {Agent} from "../../types";
import PPTStudio from "./PPTStudio";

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
