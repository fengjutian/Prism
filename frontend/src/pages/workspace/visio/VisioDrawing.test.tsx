import {act} from "react";
import {createRoot} from "react-dom/client";
import {MemoryRouter} from "react-router-dom";
import {expect, it, vi} from "vitest";
import {api} from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent, Conversation} from "../../../types";
import {VisioSubmit} from "./VisioDrawing";

it("sends the original drawing only after the expert conversation is loaded", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const host = document.createElement("div");
  const root = createRoot(host);
  const workspace = useWorkspace.getState();
  const chat = useChat.getState();
  const conversation = {id: "drawing"} as Conversation;
  const file = new File(["source"], "source.vsdx");
  const send = vi.fn(async () => true);
  const setInput = vi.fn();
  vi.spyOn(api, "createConversation").mockResolvedValue(conversation);
  useWorkspace.setState({addToDock: vi.fn()});
  useChat.setState({send, setInput, load: async () => useChat.setState({conversation})});
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <MemoryRouter>
            <VisioSubmit file={file} agent={{id: "expert"} as Agent} prompt="edit node" onBusy={vi.fn()} />
          </MemoryRouter>
        </PreferencesProvider>,
      ),
    );
    expect(send).not.toHaveBeenCalled();
    await act(async () => host.querySelector("button")?.click());
    expect(api.createConversation).toHaveBeenCalledWith("expert", "craft");
    expect(setInput).toHaveBeenCalledWith(expect.stringContaining("edit node"));
    expect(send).toHaveBeenCalledWith([file]);
  } finally {
    await act(async () => root.unmount());
    useWorkspace.setState(workspace);
    useChat.setState(chat);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
