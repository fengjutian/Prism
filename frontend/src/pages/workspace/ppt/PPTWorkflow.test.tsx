import {IDBFactory, IDBKeyRange} from "fake-indexeddb";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import {api} from "../../../api";
import type {Me, Conversation, SendMessageResponse} from "../../../types";
import {useAuth} from "../../../stores/auth";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {PPTAssistant} from "./PPTAssistant";
import {usePPTDrafts} from "./PPTDrafts";
import {PPTCanvas} from "./PPTCanvas";

const draft = {
  id: "one",
  name: "test",
  theme: 1,
  index: 0,
  slides: [{title: "Before", body: "Body", notes: "Speech"}],
};
function DraftTest({editing}: {editing: boolean}) {
  const {items, status} = usePPTDrafts(draft, editing);
  return <div>{editing ? status : items[0]?.slides[0].notes}</div>;
}
it("recovers saved notes on remount and isolates users", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("IDBKeyRange", IDBKeyRange);
  const prev = useAuth.getState();
  useAuth.setState({me: {key_id: "one"} as Me});
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<DraftTest editing />));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 450));
    });
    expect(host.textContent).toBe("saved");
    await act(async () => root.render(<DraftTest key="new" editing={false} />));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
    });
    expect(host.textContent).toBe("Speech");
    await act(async () => {
      useAuth.setState({me: {key_id: "two"} as Me});
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
    });
    expect(host.textContent).toBe("");
  } finally {
    await act(async () => root.unmount());
    useAuth.setState(prev);
    vi.unstubAllGlobals();
  }
});
it("previews an expert response before applying, and allows rejection", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.spyOn(api, "createConversation").mockResolvedValue({id: "c"} as Conversation);
  vi.spyOn(api, "sendMessage").mockResolvedValue({
    assistant_message: {content: JSON.stringify([{title: "After", body: "New"}])},
  } as SendMessageResponse);
  const apply = vi.fn();
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const click = (label: string) =>
    act(async () => {
      Array.from(host.querySelectorAll("button"))
        .find((b) => b.textContent === label)
        ?.click();
    });
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <PPTAssistant agentId="agent" index={0} slide={draft.slides[0]} apply={apply} />
        </PreferencesProvider>,
      ),
    );
    await click("重写本页");
    expect(host.textContent).toContain("After");
    await click("拒绝修改");
    expect(apply).not.toHaveBeenCalled();
    await click("重写本页");
    await click("接受修改");
    expect(apply).toHaveBeenCalledWith([expect.objectContaining({title: "After", notes: "Speech"})]);
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <PPTCanvas index={0} slide={draft.slides[0]} update={apply} />
        </PreferencesProvider>,
      ),
    );
    await act(async () => {
      host.querySelector(".ppt-inline")?.dispatchEvent(new MouseEvent("dblclick", {bubbles: true}));
    });
    expect(host.querySelector("textarea")?.value).toBe("Before");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
