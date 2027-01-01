import {act, type ReactNode} from "react";
import {createRoot} from "react-dom/client";
import {it, expect, vi} from "vitest";
import * as api from "../../../api";
import type {Agent, Conversation, Message, MessageCitation} from "../../../types";
import {PreferencesProvider} from "../../../preferences/Preferences";
import {useWorkspace} from "../../../stores/workspace";
import {blank, merge, parseMap, topic, type MapDoc} from "./model";
import {readContribution, combineIdeas} from "./research";
import {withoutEvidence} from "./evidence";
import {NodeEvidence} from "./NodeEvidence";
import {ResearchPanel} from "./ResearchPanel";

const ref: MessageCitation = {
  base_id: "kb",
  document_id: "doc",
  chunk_id: "chunk",
  label: "K1",
  document: "Report",
  seq: 3,
};
const content = '[0,"Plan"]\n[1,"Evidence [K1]"]\n[1,"Idea [K9]"]';
const cited = () => readContribution({content, citations: [ref]}, "Analyst", ["kb"]);
it("keeps only selected server references and excludes metadata from prompts", () => {
  const doc = combineIdeas("Plan", [cited()]);
  const copy = parseMap(JSON.stringify(doc));
  expect(copy.root.children[0].sources).toEqual([ref]);
  expect(copy.root.children[1].sources).toBeUndefined();
  expect(JSON.stringify(copy, withoutEvidence)).not.toContain("chunk");
  expect(() => readContribution({content, citations: [ref]}, "A", ["other"])).toThrow();
  expect(() => readContribution({content, citations: []}, "A", ["kb"])).toThrow();
  expect(() => parseMap(JSON.stringify(doc).replace('"doc"', '"../doc"'))).toThrow();
  const branch = blank("New");
  branch.root.id = doc.root.children[0].id;
  branch.base = `r:${branch.root.id}`;
  const updated = merge(doc, branch, "r");
  expect(updated.root.children[0].sources).toBeUndefined();
  expect(updated.root.children[0].contributors).toBeUndefined();
});
it("merges shared ideas under the same parent without losing attribution", () => {
  const a = readContribution({content: '[0,"Plan"]\n[1,"Pilot"]\n[2,"Feedback"]'}, "Product", []);
  const b = readContribution(
    {content: '[0,"Plan"]\n[1,"pilot"]\n[2,"Budget"]\n[1,"Review"]\n[2,"Feedback"]'},
    "Finance",
    [],
  );
  const doc = combineIdeas("Plan", [a, b]);
  expect(doc.root.children).toHaveLength(2);
  expect(doc.root.children[0].contributors).toEqual(["Product", "Finance"]);
  expect(doc.root.children[0].children.map((n) => n.text)).toEqual(["Feedback", "Budget"]);
  expect(doc.root.children[1].children[0].contributors).toEqual(["Finance"]);
});
async function mount(ui: ReactNode, test: () => Promise<void>) {
  const before = useWorkspace.getState();
  useWorkspace.setState({
    agents: ["Mind Map Expert", "Finance", "Product"].map((name) => ({name, id: name}) as Agent),
  });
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
  const el = document.createElement("div");
  document.body.append(el);
  const root = createRoot(el);
  try {
    await act(async () => root.render(<PreferencesProvider>{ui}</PreferencesProvider>));
    await test();
  } finally {
    await act(async () => root.unmount());
    el.remove();
    useWorkspace.setState(before);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
}
async function click(name: string) {
  const button = Array.from(document.querySelectorAll("button")).find((el) => el.textContent === name);
  expect(button, name).toBeDefined();
  await act(async () => button?.click());
}
function responses() {
  const create = vi
    .spyOn(api.api, "createConversation")
    .mockImplementation(async (id) => ({id}) as Conversation);
  vi.spyOn(api, "sendMessageStream").mockImplementation(async (id, _, h) => {
    if (id === "Finance") throw Error();
    h.onCompleted?.({
      run_id: "r",
      user_message: {} as Message,
      assistant_message: {content, citations: [ref]} as Message,
    });
  });
  return create;
}
it("binds a chosen base and adds its sourced nodes only after confirmation", async () => {
  const create = responses();
  vi.spyOn(api, "request").mockResolvedValue({
    items: [
      {id: "kb", name: "Docs"},
      {id: "hidden", name: "Hidden", allowed_agent_ids: ["other"]},
    ],
    total: 2,
  });
  const apply = vi.fn<(doc: MapDoc, append: boolean) => boolean>(() => true);
  await mount(<ResearchPanel selected={topic("Plan")} revision="r" apply={apply} />, async () => {
    await click("知识库导图");
    expect(document.body.textContent).not.toContain("Hidden");
    await click("Docs");
    await click("检索并生成");
    expect(create).toHaveBeenCalledWith("Mind Map Expert", "ask", {knowledge_base_ids: ["kb"]});
    expect(apply).not.toHaveBeenCalled();
    await click("添加到选中节点");
    expect(apply).toHaveBeenCalledWith(
      expect.objectContaining({root: expect.objectContaining({text: "Plan"})}),
      true,
    );
    const doc = apply.mock.calls[0][0];
    expect(doc.root.children[0].sources).toEqual([ref]);
  });
});
it("keeps successful branches after a failed expert and supports exclusion", async () => {
  const create = responses();
  const apply = vi.fn(() => true);
  await mount(<ResearchPanel selected={topic("Plan")} revision="r" apply={apply} />, async () => {
    await click("专家头脑风暴");
    await click("Product");
    await click("Finance");
    await click("开始头脑风暴");
    expect(create).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("未返回有效分支");
    await click("移出导图");
    await click("替换当前导图");
    expect(apply).not.toHaveBeenCalled();
    await click("加入导图");
    await click("替换当前导图");
    expect(apply).toHaveBeenCalledTimes(1);
  });
});
it("shows an unavailable source instead of unrelated or stale passage text", async () => {
  vi.spyOn(api.api, "knowledgePassages").mockResolvedValue([{seq: 2, text: "Unrelated passage"}]);
  await mount(<NodeEvidence node={cited().children[0]} />, async () => {
    await click("查看来源：Report · 段落 3");
    expect(document.body.textContent).toContain("原文不可用");
    expect(document.body.textContent).not.toContain("Unrelated passage");
  });
});
it("requests the exact passage on demand and does not cache it in the map", async () => {
  const lookup = vi
    .spyOn(api.api, "knowledgePassages")
    .mockResolvedValue([{seq: 3, text: "Original passage", page_number: 8}]);
  const node = cited().children[0];
  await mount(<NodeEvidence node={node} />, async () => {
    expect(lookup).not.toHaveBeenCalled();
    await click("查看来源：Report · 段落 3");
    expect(lookup).toHaveBeenCalledWith("kb", "doc", 3, "chunk");
    expect(document.body.textContent).toContain("Original passage");
    expect(JSON.stringify(node)).not.toContain("Original passage");
  });
});
