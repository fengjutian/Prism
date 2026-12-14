import {act, createRef} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import type {KnowledgePassage, KnowledgeSearchResponse} from "../../../types";
import {KnowledgeSearchPanel} from "./KnowledgeSearchPanel";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return {promise, resolve};
}

it("ignores old search and passage results after switching away and back", async () => {
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const container = document.createElement("div");
  const root = createRoot(container);
  const sectionRef = createRef<HTMLElement>();
  const oldSearch = deferred<KnowledgeSearchResponse>();
  const oldPassage = deferred<KnowledgePassage[]>();
  const hit = {document: "Policy", document_id: "doc", seq: 4, score: 1, text: "current result"};
  const search = vi
    .spyOn(api, "searchKnowledge")
    .mockResolvedValueOnce({hits: [hit], count: 1})
    .mockReturnValueOnce(oldSearch.promise)
    .mockResolvedValueOnce({hits: [hit], count: 1});
  const preview = vi.spyOn(api, "knowledgePassages").mockReturnValueOnce(oldPassage.promise);
  const onError = vi.fn();
  const render = (id: string) =>
    act(async () =>
      root.render(
        <PreferencesProvider>
          <KnowledgeSearchPanel key={id} baseId={id} sectionRef={sectionRef} onError={onError} />
        </PreferencesProvider>,
      ),
    );
  async function submit(query: string) {
    const input = container.querySelector<HTMLInputElement>(".ui-input-search input")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, query);
      input.dispatchEvent(new Event("input", {bubbles: true}));
    });
    await act(async () => container.querySelector<HTMLButtonElement>(".ui-input-search button")!.click());
  }
  try {
    await render("a");
    await submit("initial");
    await act(async () =>
      [...container.querySelectorAll("button")]
        .find((button) => button.textContent?.trim() === "查看上下文")
        ?.click(),
    );
    expect(preview).toHaveBeenCalledWith("a", "doc", 4);
    await submit("stale");
    await render("b");
    await render("a");
    await submit("fresh");
    await act(async () => {
      oldSearch.resolve({hits: [{...hit, text: "stale result"}], count: 1});
      oldPassage.resolve([{seq: 4, text: "stale passage"}]);
    });
    expect(search).toHaveBeenLastCalledWith("a", "fresh", 4, true, {category: "", source: ""});
    expect(container.textContent).toContain("current result");
    expect(container.textContent).not.toMatch(/stale (result|passage)/);
    expect(container.querySelector(".ui-input-search button")).not.toHaveProperty("disabled", true);
    expect(onError).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
