import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {PreferencesProvider} from "../../../preferences/Preferences";
import DeckOverview from "./DeckOverview";

const {draft, destroy} = vi.hoisted(() => ({draft: vi.fn(), destroy: vi.fn()}));
vi.mock("../../../stores/chat", () => ({useChat: {getState: () => ({input: "Draft", setInput: draft})}}));
vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({
    destroy,
    promise: Promise.resolve({
      numPages: 3,
      getPage: async () => ({
        getViewport: () => ({width: 640, height: 360}),
        render: () => ({promise: Promise.resolve()}),
        cleanup: vi.fn(),
      }),
    }),
  }),
}));
it("renders all thumbnails and drafts an ordered selection without sending", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
    () => ({}) as CanvasRenderingContext2D,
  );
  vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockReturnValue("data:image/jpeg;base64,AA==");
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const close = vi.fn();
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          <DeckOverview id="deck-42" url="blob:deck" close={close} />
        </PreferencesProvider>,
      ),
    );
    const pages = host.querySelectorAll<HTMLButtonElement>(".deck-overview-grid button");
    expect(pages).toHaveLength(3);
    act(() => {
      pages[2].click();
      pages[0].click();
    });
    const tools = host.querySelectorAll<HTMLButtonElement>(".deck-overview-tools button");
    act(() => tools[1].click());
    expect(draft.mock.calls[0][0]).toContain("Draft\n");
    expect(draft.mock.calls[0][0]).toContain("deck-42");
    expect(draft.mock.calls[0][0]).toContain("1, 3");
    expect(close).toHaveBeenCalled();
  } finally {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
  expect(destroy).toHaveBeenCalled();
});
