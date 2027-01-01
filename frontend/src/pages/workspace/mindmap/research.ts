import type {Message} from "../../../types";
import {streamedTree} from "./LiveMap";
import {blank, parseMap, topic, type Topic} from "./model";
import {readEvidence} from "./evidence";

export function readContribution(
  message: Pick<Message, "content" | "citations">,
  author: string,
  baseIds: string[],
) {
  const citations = new Map(
    (message.citations ?? []).filter((c) => baseIds.includes(c.base_id)).map((c) => [c.label, c]),
  );
  const root = streamedTree(message.content, true);
  if (!root) throw Error();
  let cited = 0;
  function decorate(node: Topic) {
    const labels = new Set(Array.from(node.text.matchAll(/\[([KCFG]\d+)\]/g), (m) => m[1]));
    const sources = [...labels].flatMap((label) => citations.get(label) ?? []);
    node.text = node.text.replace(/\[([KCFG]\d+)\]/g, "").trim();
    if (!node.text) throw Error();
    if (sources.length) cited++;
    Object.assign(node, readEvidence({contributors: [author], sources}));
    for (const c of node.children) decorate(c);
  }
  decorate(root);
  if (baseIds.length && !cited) throw Error();
  return root;
}

export function combineIdeas(title: string, ideas: Topic[]) {
  const doc = blank(title);
  function add(parent: Topic, idea: Topic) {
    const key = (s: string) => s.trim().normalize("NFKC").replace(/\s+/g, " ").toLowerCase();
    let dest = parent.children.find((item) => key(item.text) === key(idea.text));
    if (!dest) {
      dest = topic(idea.text);
      parent.children.push(dest);
    }
    const refs = new Map(
      [...(dest.sources ?? []), ...(idea.sources ?? [])].map((c) => [
        JSON.stringify([c.base_id, c.document_id, c.chunk_id]),
        c,
      ]),
    );
    Object.assign(
      dest,
      readEvidence({
        sources: [...refs.values()],
        contributors: [...new Set([...(dest.contributors ?? []), ...(idea.contributors ?? [])])],
      }),
    );
    for (const child of idea.children) add(dest, child);
  }
  for (const idea of ideas) {
    if (idea.children.length && idea.text.trim() === title.trim()) {
      for (const c of idea.children) add(doc.root, c);
      if (idea.sources?.length) doc.root.sources = [...(doc.root.sources ?? []), ...idea.sources];
    } else add(doc.root, idea);
  }
  return parseMap(JSON.stringify(doc));
}
