import {strToU8, zipSync} from "fflate";
import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import * as api from "../../../api";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {archive, outline} from "./importMap";
import {blank, markdown, topic, xmind} from "./model";
import {LiveMap, streamedTree} from "./LiveMap";
import {Versions} from "./Versions";
import {useWorkspace} from "../../../stores/workspace";
import type {Agent, Conversation, Message} from "../../../types";

function pack(parts: Record<string, string>) {
  return zipSync(Object.fromEntries(Object.entries(parts).map(([k, v]) => [k, new Uint8Array(strToU8(v))])));
}
it("round trips XMind and markdown and preserves order", () => {
  const d = blank("Topic");
  d.root.children.push(topic("A"), topic("B"));
  d.root.children[0].children.push(topic("Detail"));
  expect(archive(xmind(d), "xmind", "New").root).toEqual(d.root);
  expect(markdown(outline(markdown(d.root), "Title").root)).toEqual(markdown(d.root));
  expect(() => archive(pack({"content.json": "[{},{}]"}), "xmind", "New")).toThrow();
});
it("extracts paragraphs, slides and worksheets from Office archives", () => {
  const p = "<p><r><t>First</t></r></p><p><t>Second</t></p>";
  const word = archive(pack({"word/document.xml": `<doc>${p}</doc>`}), "docx", "Notes");
  expect(word.root.children.map((c) => c.text)).toEqual(["First", "Second"]);
  const deck = archive(pack({"ppt/slides/slide1.xml": `<slide>${p}</slide>`}), "pptx", "Deck");
  expect(deck.root.children[0].children[0].text).toBe("Second");
  const book = archive(
    pack({
      "xl/workbook.xml": '<book><sheet name="Sales"/></book>',
      "xl/sharedStrings.xml": "<sst><si><t>West</t></si></sst>",
      "xl/worksheets/sheet1.xml": '<sheet><row><c t="s"><v>0</v></c><c><v>20</v></c></row></sheet>',
    }),
    "xlsx",
    "Data",
  );
  expect(book.root.children[0].children[0].text).toBe("West · 20");
});
it("follows the Office relationship order instead of numeric filenames", () => {
  const refs =
    '<Relationships><Relationship Id="a" Target="slides/slide1.xml"/><Relationship Id="b" Target="/ppt/slides/slide2.xml"/></Relationships>';
  const deck = archive(
    pack({
      "ppt/presentation.xml":
        '<doc xmlns:r="urn:rel"><sldId id="12" r:id="b"/><sldId id="13" r:id="a"/></doc>',
      "ppt/_rels/presentation.xml.rels": refs,
      "ppt/slides/slide1.xml": "<p><t>First</t></p>",
      "ppt/slides/slide2.xml": "<p><t>Second</t></p>",
    }),
    "pptx",
    "Deck",
  );
  expect(deck.root.children.map((c) => c.text)).toEqual(["Second", "First"]);
  const book = archive(
    pack({
      "xl/workbook.xml":
        '<book xmlns:r="urn:rel"><sheet name="South" r:id="b"/><sheet name="North" r:id="a"/></book>',
      "xl/_rels/workbook.xml.rels": refs
        .replaceAll("slides/slide", "worksheets/sheet")
        .replace("/ppt/", "/xl/"),
      "xl/worksheets/sheet1.xml": "<row><c><v>100</v></c></row>",
      "xl/worksheets/sheet2.xml": "<row><c><v>200</v></c></row>",
    }),
    "xlsx",
    "Book",
  );
  expect(book.root.children[0].text).toBe("South");
  expect(book.root.children[0].children[0].text).toBe("200");
});
it("previews complete streamed rows and rejects invalid tree depth", () => {
  expect(streamedTree('[0,"Top"]\n[1,"Partial', false)?.text).toBe("Top");
  expect(() => streamedTree('[0,"Top"]\n[2,"Bad"]', true)).toThrow();
  expect(() => streamedTree('[0,"A"]\n[0,"B"]', true)).toThrow();
});
async function panel(
  fn: (el: HTMLElement, click: (name: string) => Promise<void>) => Promise<void>,
  cloud = false,
) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}));
  const old = useWorkspace.getState();
  useWorkspace.setState({agents: [{id: "a", name: "Mind Map Expert"} as Agent]});
  const el = document.createElement("div"),
    root = createRoot(el),
    doc = blank("Top");
  const click = async (name: string) => {
    const button = Array.from(el.querySelectorAll("button")).find((b) => b.textContent === name);
    expect(button, name).toBeDefined();
    await act(async () => button?.click());
  };
  try {
    await act(async () =>
      root.render(
        <PreferencesProvider>
          {cloud ? (
            <Versions
              documentKey="d"
              storage="mmtest"
              restore={(map, id) => {
                el.dataset.result = map.root.text;
                el.dataset.key = id;
              }}
              doc={doc}
            />
          ) : (
            <LiveMap
              doc={doc}
              node={doc.root}
              revision="rev"
              prompt="Plan"
              apply={(map) => {
                el.dataset.result = map.root.text;
              }}
            />
          )}
        </PreferencesProvider>,
      ),
    );
    await fn(el, click);
  } finally {
    await act(async () => root.unmount());
    useWorkspace.setState(old);
    localStorage.removeItem("mmtest.cloud.d");
    if (el.dataset.key) localStorage.removeItem(`mmtest.cloud.${el.dataset.key}`);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
}
it("restores a historic document locally and retains the latest server revision for saving", async () => {
  localStorage.setItem("mmtest.cloud.d", JSON.stringify({id: "cloud", revision: 3}));
  const snapshot = (revision: number, title: string) => ({
    revision,
    files: [{name: "map.mindmap.json", text: JSON.stringify(blank(title))}],
  });
  const req = vi
    .spyOn(api, "request")
    .mockResolvedValueOnce([2, 1])
    .mockResolvedValueOnce({items: [], total: 0})
    .mockResolvedValueOnce(snapshot(3, "Recent"))
    .mockResolvedValueOnce(snapshot(1, "Earlier"));
  await panel(async (el, click) => {
    await click("云端与历史");
    await click("v1");
    expect(el.dataset.result).toBeUndefined();
    await click("恢复「Earlier」版本 1 到本机");
    expect(el.dataset.result).toBe("Earlier");
    expect(JSON.parse(localStorage.getItem(`mmtest.cloud.${el.dataset.key}`) ?? "null")).toEqual({
      id: "cloud",
      revision: 3,
    });
    expect(req.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  }, true);
});
it("applies live suggestions only after confirmation", async () => {
  vi.spyOn(api.api, "createConversation").mockResolvedValue({id: "chat"} as Conversation);
  vi.spyOn(api, "sendMessageStream").mockImplementation(async (_, __, h) => {
    h.onCompleted?.({
      run_id: "r",
      user_message: {} as Message,
      assistant_message: {content: '[0,"Plan"]\n[1,"Next"]'} as Message,
    });
  });
  await panel(async (el, click) => {
    await click("实时生成");
    expect(el.dataset.result).toBeUndefined();
    expect(el.textContent).toContain("Next");
    await click("替换当前导图");
    expect(el.dataset.result).toBe("Plan");
  });
});
it("stops the active run and discards late output", async () => {
  vi.spyOn(api.api, "createConversation").mockResolvedValue({id: "chat"} as Conversation);
  const stop = vi.spyOn(api.api, "cancelChatRun").mockResolvedValue(undefined as never);
  let finish = () => {};
  vi.spyOn(api, "sendMessageStream").mockImplementation(async (_, __, h) => {
    h.onStarted?.("run");
    h.onDelta?.('[0,"Pending"]\n');
    await new Promise<void>((resolve) => {
      finish = resolve;
    });
    h.onCompleted?.({
      run_id: "run",
      user_message: {} as Message,
      assistant_message: {content: '[0,"Late"]'} as Message,
    });
  });
  await panel(async (el, click) => {
    await click("实时生成");
    expect(el.textContent).toContain("Pending");
    await click("停止生成");
    await act(async () => finish());
    expect(stop).toHaveBeenCalledWith("chat", "run");
    expect(el.textContent).not.toContain("Late");
    expect(el.dataset.result).toBeUndefined();
  });
});
it("keeps the previous revision on a cloud conflict", async () => {
  const link = JSON.stringify({id: "cloud", revision: 4});
  localStorage.setItem("mmtest.cloud.d", link);
  const put = vi.spyOn(api, "request").mockRejectedValue(new api.ApiError("Conflict", 409));
  await panel(async (el, click) => {
    await click("保存版本 · 4");
    expect(put.mock.calls[0][0]).toBe("/conversations/cloud/canvas");
    expect(JSON.parse(String(put.mock.calls[0][1]?.body)).revision).toBe(4);
    expect(localStorage.getItem("mmtest.cloud.d")).toBe(link);
    expect(el.textContent).toContain("云端已有新版本");
  }, true);
});
