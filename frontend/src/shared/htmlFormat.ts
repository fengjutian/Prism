const VOID_TAGS = new Set([
  "area",
  "base",
  "br",
  "col",
  "embed",
  "hr",
  "img",
  "input",
  "link",
  "meta",
  "param",
  "source",
  "track",
  "wbr",
]);

const RAW_TAGS = new Set(["script", "style", "pre", "textarea"]);

const INLINE_TAGS = new Set([
  "a",
  "abbr",
  "b",
  "bdi",
  "bdo",
  "br",
  "button",
  "cite",
  "code",
  "data",
  "del",
  "dfn",
  "em",
  "i",
  "img",
  "input",
  "ins",
  "kbd",
  "label",
  "mark",
  "q",
  "s",
  "samp",
  "select",
  "small",
  "span",
  "strong",
  "sub",
  "sup",
  "time",
  "u",
  "var",
  "wbr",
]);

function escapeText(value: string): string {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function escapeAttribute(value: string): string {
  return value.replace(/&/g, "&amp;").replace(/"/g, "&quot;");
}

function collapseWhitespace(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

function startTag(element: Element): string {
  const tag = element.tagName.toLowerCase();
  let attributes = "";
  for (const attribute of Array.from(element.attributes)) {
    attributes += ` ${attribute.name}="${escapeAttribute(attribute.value)}"`;
  }
  return `<${tag}${attributes}>`;
}

function endTag(element: Element): string {
  return `</${element.tagName.toLowerCase()}>`;
}

function hasOnlyInlineContent(element: Element): boolean {
  for (const child of Array.from(element.childNodes)) {
    if (child.nodeType === 3) {
      if ((child.textContent ?? "").trim()) return true;
    } else if (child.nodeType === 1) {
      const tag = (child as Element).tagName.toLowerCase();
      if (!INLINE_TAGS.has(tag)) return false;
    } else if (child.nodeType !== 8) {
      return false;
    }
  }
  return true;
}

function inlineNode(node: Node): string {
  if (node.nodeType === 3) return escapeText((node.textContent ?? "").replace(/\s+/g, " "));
  if (node.nodeType === 8) return `<!--${(node as Comment).data}-->`;
  if (node.nodeType !== 1) return "";
  const element = node as Element;
  const tag = element.tagName.toLowerCase();
  if (VOID_TAGS.has(tag)) return startTag(element);
  if (RAW_TAGS.has(tag)) return element.outerHTML;
  return `${startTag(element)}${Array.from(element.childNodes).map(inlineNode).join("")}${endTag(element)}`;
}

function serializeNode(node: Node, depth: number, lines: string[]): void {
  const indent = "  ".repeat(depth);
  if (node.nodeType === 3) {
    const text = collapseWhitespace(node.textContent ?? "");
    if (text) lines.push(`${indent}${escapeText(text)}`);
    return;
  }
  if (node.nodeType === 8) {
    lines.push(`${indent}<!--${(node as Comment).data}-->`);
    return;
  }
  if (node.nodeType !== 1) return;

  const element = node as Element;
  const tag = element.tagName.toLowerCase();
  if (VOID_TAGS.has(tag)) {
    lines.push(`${indent}${startTag(element)}`);
    return;
  }
  if (RAW_TAGS.has(tag)) {
    lines.push(`${indent}${element.outerHTML}`);
    return;
  }
  if (INLINE_TAGS.has(tag) || hasOnlyInlineContent(element)) {
    lines.push(`${indent}${inlineNode(element)}`);
    return;
  }

  lines.push(`${indent}${startTag(element)}`);
  for (const child of Array.from(element.childNodes)) {
    serializeNode(child, depth + 1, lines);
  }
  lines.push(`${indent}${endTag(element)}`);
}

/** 把 HTML 源码按标签层级缩进，脚本/样式/预格式化内容保持原样。 */
export function formatHtml(html: string): string {
  if (!html.trim()) return html;
  const doc = new DOMParser().parseFromString(html, "text/html");
  const lines: string[] = [];
  if (doc.doctype) lines.push(`<!DOCTYPE ${doc.doctype.name}>`);
  for (const child of Array.from(doc.childNodes)) {
    if (child.nodeType === 10) continue;
    serializeNode(child, 0, lines);
  }
  return lines.join("\n");
}
