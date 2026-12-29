/**
 * 轻量 Markdown 渲染器（对话区专用）。
 *
 * 为什么自己写而不是引第三方：
 * 1. 模型输出是**不可信内容**，这里全程不碰 `dangerouslySetInnerHTML`——
 *    一切都变成 React 元素，原始 HTML 只当普通文本显示，注入不了脚本。
 * 2. 链接只放行 `http:` / `https:` / `mailto:` 与站内相对路径，
 *    `javascript:`、`data:` 这类协议一律降级成纯文本。
 * 3. 只覆盖对话里真正常用的语法：标题、粗体、斜体、删除线、行内代码、
 *    围栏代码块、有序/无序列表、引用、分割线、表格、链接与图片。
 *
 * 解析分两层：块级（`parseMarkdown`）与行内（`renderInline`）。
 * 块级解析结果是纯数据，可以脱离 React 单测。
 */
import {Download} from "lucide-react";
import {createContext, Fragment, memo, useContext, useState} from "react";
import type {ReactNode} from "react";
import {Button} from "../form/button";

type ArtifactDownload = (id: string) => Promise<void>;
const ArtifactDownloadContext = createContext<ArtifactDownload | undefined>(undefined);

function ArtifactDownloadLink({id, children}: {id: string; children: ReactNode}) {
  const download = useContext(ArtifactDownloadContext);
  const [busy, setBusy] = useState(false);
  if (!download) return <>{children}</>;
  return (
    <Button
      type="link"
      size="small"
      loading={busy}
      disabled={busy}
      icon={<Download size={14} aria-hidden="true" />}
      onClick={async () => {
        setBusy(true);
        try {
          await download(id);
        } finally {
          setBusy(false);
        }
      }}
    >
      {children}
    </Button>
  );
}

const WordDownloadContext = createContext<((conversationId: string, messageId: string) => void) | undefined>(
  undefined,
);

function WordDownloadButton({
  conversationId,
  messageId,
  children,
}: {
  conversationId: string;
  messageId: string;
  children: ReactNode;
}) {
  const downloadWord = useContext(WordDownloadContext);
  return (
    <Button
      size="small"
      icon={<Download size={14} aria-hidden="true" />}
      disabled={!downloadWord}
      onClick={() => downloadWord?.(conversationId, messageId)}
    >
      {children}
    </Button>
  );
}

/* ------------------------------------------------------------------ */
/* 块级 AST                                                            */
/* ------------------------------------------------------------------ */

export type MarkdownListItem = {text: string; children: MarkdownListItem[]};

/** 表格列对齐方式。 */
export type MarkdownAlign = "left" | "center" | "right";

export type MarkdownBlock =
  | {kind: "heading"; level: number; text: string}
  | {kind: "paragraph"; text: string}
  | {kind: "code"; lang: string; code: string}
  | {kind: "list"; ordered: boolean; start: number; items: MarkdownListItem[]}
  | {kind: "quote"; children: MarkdownBlock[]}
  | {kind: "rule"}
  | {kind: "table"; head: string[]; align: (MarkdownAlign | null)[]; rows: string[][]};

/** 列表项前缀：`- ` / `* ` / `1. `，带缩进层级。 */
const LIST_MARKER = /^(\s*)(?:([-*+])|(\d{1,9})[.)])\s+(.*)$/;

/** 围栏代码块开头：``` 或 ~~~，可选语言。 */
const FENCE_OPEN = /^\s{0,3}(`{3,}|~{3,})[ \t]*([\w+#.-]*)[ \t]*$/;

/** 分割线：三个以上的 - / * / _。 */
const RULE = /^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/;

/** 引用行。 */
const QUOTE = /^\s{0,3}>[ \t]?(.*)$/;

/** 标题：# 到 ######。 */
const HEADING = /^\s{0,3}(#{1,6})\s+(.*)$/;

/** 表格分隔行：| --- | :--: | --: | */
const TABLE_DIVIDER = /^\s{0,3}\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;

function isWordChar(ch: string): boolean {
  return /[\w\u00c0-\uffff]/.test(ch);
}

/** 一行是不是表格行（至少有一个竖线）。 */
function isTableRow(line: string): boolean {
  return line.includes("|");
}

function isTableStart(line: string, nextLine: string): boolean {
  return isTableRow(line) && nextLine.includes("|") && TABLE_DIVIDER.test(nextLine);
}

/** 拆表格行：去掉首尾空单元格。 */
function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

/** 读表格对齐方式：left / center / right / null（默认）。 */
function readAlign(cell: string): MarkdownAlign | null {
  const value = cell.trim();
  if (!/^:?-{1,}:?$/.test(value)) return null;
  const left = value.startsWith(":");
  const right = value.endsWith(":");
  if (left && right) return "center";
  if (left) return "left";
  if (right) return "right";
  return null;
}

/** 把扁平的列表项按缩进还原成树。 */
function buildListTree(entries: {indent: number; text: string}[]): MarkdownListItem[] {
  const root: MarkdownListItem[] = [];
  const stack: {indent: number; items: MarkdownListItem[]}[] = [{indent: -1, items: root}];
  for (const entry of entries) {
    while (stack.length > 1 && entry.indent <= stack[stack.length - 1].indent) stack.pop();
    const parent = stack[stack.length - 1];
    const item: MarkdownListItem = {text: entry.text, children: []};
    parent.items.push(item);
    stack.push({indent: entry.indent, items: item.children});
  }
  return root;
}

/**
 * 块级解析：把 Markdown 源码切成块序列。
 * 纯函数，不依赖 React，方便单测。
 */
export function parseMarkdown(source: string): MarkdownBlock[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: MarkdownBlock[] = [];
  let index = 0;

  while (index < lines.length) {
    const line = lines[index] ?? "";

    // 空行：块之间的分隔
    if (!line.trim()) {
      index += 1;
      continue;
    }

    // 围栏代码块
    const fence = FENCE_OPEN.exec(line);
    if (fence) {
      const marker = (fence[1] ?? "").charAt(0);
      const length = (fence[1] ?? "").length;
      const lang = (fence[2] ?? "").toLowerCase();
      const body: string[] = [];
      index += 1;
      while (index < lines.length) {
        const current = lines[index] ?? "";
        const closing = /^\s{0,3}(`{3,}|~{3,})\s*$/.exec(current);
        if (closing && (closing[1] ?? "").charAt(0) === marker && (closing[1] ?? "").length >= length) {
          index += 1;
          break;
        }
        body.push(current);
        index += 1;
      }
      blocks.push({kind: "code", lang, code: body.join("\n")});
      continue;
    }

    // 分割线
    if (RULE.test(line)) {
      blocks.push({kind: "rule"});
      index += 1;
      continue;
    }

    // 标题
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({kind: "heading", level: (heading[1] ?? "#").length, text: (heading[2] ?? "").trim()});
      index += 1;
      continue;
    }

    // 引用
    if (QUOTE.test(line)) {
      const body: string[] = [];
      while (index < lines.length) {
        const current = lines[index] ?? "";
        const quoted = QUOTE.exec(current);
        if (!quoted) break;
        body.push(quoted[1] ?? "");
        index += 1;
      }
      blocks.push({kind: "quote", children: parseMarkdown(body.join("\n"))});
      continue;
    }

    // 表格：当前行有竖线，且下一行是分隔行
    if (isTableStart(line, lines[index + 1] ?? "")) {
      const head = splitTableRow(line);
      const align = splitTableRow(lines[index + 1] ?? "").map(readAlign);
      index += 2;
      const rows: string[][] = [];
      while (index < lines.length && isTableRow(lines[index] ?? "")) {
        rows.push(splitTableRow(lines[index] ?? ""));
        index += 1;
      }
      blocks.push({kind: "table", head, align, rows});
      continue;
    }

    // 列表
    const marker = LIST_MARKER.exec(line);
    if (marker) {
      const ordered = Boolean(marker[3]);
      const start = ordered ? Number(marker[3]) : 1;
      const entries: {indent: number; text: string}[] = [];
      while (index < lines.length) {
        const current = lines[index] ?? "";
        const item = LIST_MARKER.exec(current);
        if (item) {
          entries.push({indent: (item[1] ?? "").length, text: (item[4] ?? "").trim()});
          index += 1;
          continue;
        }
        // 列表项的续行（缩进但不是新列表项）：并进上一项
        if (entries.length && /^\s{2,}\S/.test(current)) {
          entries[entries.length - 1].text += `\n${current.trim()}`;
          index += 1;
          continue;
        }
        break;
      }
      blocks.push({kind: "list", ordered, start, items: buildListTree(entries)});
      continue;
    }

    // 段落：吃到下一个块级起点为止
    const paragraph: string[] = [];
    while (index < lines.length) {
      const current = lines[index] ?? "";
      if (!current.trim()) break;
      if (
        FENCE_OPEN.test(current) ||
        RULE.test(current) ||
        HEADING.test(current) ||
        QUOTE.test(current) ||
        LIST_MARKER.test(current) ||
        isTableStart(current, lines[index + 1] ?? "")
      )
        break;
      paragraph.push(current);
      index += 1;
    }
    if (paragraph.length) {
      blocks.push({kind: "paragraph", text: paragraph.join("\n")});
    }
  }

  return blocks;
}

/* ------------------------------------------------------------------ */
/* 行内解析                                                            */
/* ------------------------------------------------------------------ */

/** 只放行这些协议，外加站内相对路径。 */
const SAFE_PROTOCOL = /^(https?:|mailto:)/i;

/**
 * 链接地址白名单。
 * 返回 null 表示**不可点**，调用方应当只显示文字。
 */
export function safeUrl(url: string): string | null {
  const value = url.trim();
  if (!value) return null;
  // 站内相对路径与锚点
  if (/^(\/|#|\.\/|\.\.\/)/.test(value)) return value;
  if (SAFE_PROTOCOL.test(value)) return value;
  return null;
}

/** 匹配行内代码：反引号可成对出现。 */
function matchInlineCode(text: string, start: number): {content: string; end: number} | null {
  const fence = /^(`+)/.exec(text.slice(start));
  if (!fence) return null;
  const marker = fence[1] ?? "`";
  const from = start + marker.length;
  const close = text.indexOf(marker, from);
  if (close < 0) return null;
  return {content: text.slice(from, close), end: close + marker.length};
}

/** 匹配成对定界符（粗体 / 斜体 / 删除线）。 */
function matchDelimited(
  text: string,
  start: number,
  delimiter: string,
): {content: string; end: number} | null {
  if (!text.startsWith(delimiter, start)) return null;
  const from = start + delimiter.length;
  let cursor = from;
  while (cursor < text.length) {
    if (text[cursor] === "\\") {
      cursor += 2;
      continue;
    }
    if (text.startsWith(delimiter, cursor)) {
      if (cursor === from) return null;
      return {content: text.slice(from, cursor), end: cursor + delimiter.length};
    }
    cursor += 1;
  }
  return null;
}

/** 匹配链接：`[文字](地址)` 或 `![文字](地址)`。 */
function matchLink(text: string, start: number): {label: string; url: string; end: number} | null {
  if (text[start] !== "[") return null;
  let depth = 0;
  let cursor = start;
  for (; cursor < text.length; cursor += 1) {
    if (text[cursor] === "\\") {
      cursor += 1;
      continue;
    }
    if (text[cursor] === "[") depth += 1;
    else if (text[cursor] === "]") {
      depth -= 1;
      if (depth === 0) break;
    }
  }
  if (cursor >= text.length) return null;
  const label = text.slice(start + 1, cursor);
  if (text[cursor + 1] !== "(") return null;
  const close = text.indexOf(")", cursor + 2);
  if (close < 0) return null;
  let url = text.slice(cursor + 2, close).trim();
  // 去掉可选的标题：`[x](url "title")`
  const titled = /^(\S*)\s+["'(].*["')]$/.exec(url);
  if (titled) url = titled[1] ?? "";
  return {label, url, end: close + 1};
}

/**
 * 行内渲染：把一行文字变成 React 节点数组。
 * 粗体 / 斜体内部允许再嵌行内语法。
 */
export function renderInline(text: string, keyBase = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let buffer = "";
  let counter = 0;
  const flush = () => {
    if (buffer) {
      out.push(buffer);
      buffer = "";
    }
  };
  const key = () => `${keyBase}-${counter++}`;

  let cursor = 0;
  while (cursor < text.length) {
    const ch = text[cursor] ?? "";

    // 反斜杠转义
    if (ch === "\\" && cursor + 1 < text.length) {
      buffer += text[cursor + 1];
      cursor += 2;
      continue;
    }

    // 行内代码
    if (ch === "`") {
      const code = matchInlineCode(text, cursor);
      if (code) {
        flush();
        out.push(<code key={key()}>{code.content}</code>);
        cursor = code.end;
        continue;
      }
    }

    // 图片
    if (ch === "!" && text[cursor + 1] === "[") {
      const link = matchLink(text, cursor + 1);
      const url = link ? safeUrl(link.url) : null;
      if (link && url) {
        flush();
        out.push(
          <img
            key={key()}
            className="markdown-image"
            src={url}
            alt={link.label}
            loading="lazy"
            referrerPolicy="no-referrer"
          />,
        );
        cursor = link.end;
        continue;
      }
    }

    // 链接
    if (ch === "[") {
      const link = matchLink(text, cursor);
      if (link) {
        flush();
        const url = safeUrl(link.url);
        const word = /^\/api\/v1\/conversations\/([0-9a-f-]{36})\/messages\/([0-9a-f-]{36})\/word$/i.exec(
          link.url,
        );
        const artifact =
          /^\/api\/v1\/artifacts\/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\/download$/i.exec(link.url);
        if (artifact) {
          out.push(
            <ArtifactDownloadLink key={key()} id={artifact[1]}>
              {renderInline(link.label, key())}
            </ArtifactDownloadLink>,
          );
        } else if (word) {
          out.push(
            <WordDownloadButton key={key()} conversationId={word[1]} messageId={word[2]}>
              {renderInline(link.label, key())}
            </WordDownloadButton>,
          );
        } else if (url) {
          out.push(
            <a
              key={key()}
              className="markdown-link"
              href={url}
              target="_blank"
              rel="noopener noreferrer nofollow"
            >
              {renderInline(link.label, key())}
            </a>,
          );
        } else {
          // 协议不安全：只留文字，不给可点击入口
          out.push(<Fragment key={key()}>{renderInline(link.label, key())}</Fragment>);
        }
        cursor = link.end;
        continue;
      }
    }

    // 删除线
    if (ch === "~" && text[cursor + 1] === "~") {
      const strike = matchDelimited(text, cursor, "~~");
      if (strike) {
        flush();
        out.push(<del key={key()}>{renderInline(strike.content, key())}</del>);
        cursor = strike.end;
        continue;
      }
    }

    // 粗体 / 斜体
    if (ch === "*" || ch === "_") {
      const wordBefore = cursor > 0 ? (text[cursor - 1] ?? "") : "";
      // 下划线夹在单词中间不算强调（snake_case 不该被拆开）
      const intraword = ch === "_" && isWordChar(wordBefore);
      if (!intraword) {
        const strong = matchDelimited(text, cursor, ch === "*" ? "**" : "__");
        if (strong) {
          flush();
          out.push(<strong key={key()}>{renderInline(strong.content, key())}</strong>);
          cursor = strong.end;
          continue;
        }
        const emphasis = matchDelimited(text, cursor, ch);
        if (emphasis) {
          flush();
          out.push(<em key={key()}>{renderInline(emphasis.content, key())}</em>);
          cursor = emphasis.end;
          continue;
        }
      }
    }

    buffer += ch;
    cursor += 1;
  }

  flush();
  return out;
}

/* ------------------------------------------------------------------ */
/* 渲染                                                                */
/* ------------------------------------------------------------------ */

/** 段落里的换行按 GFM 规则变成软换行。 */
function renderParagraph(text: string, keyBase: string): ReactNode {
  const lines = text.split("\n");
  return (
    <p key={keyBase}>
      {lines.map((line, index) => (
        <Fragment key={`${keyBase}-l${index}`}>
          {index > 0 && <br />}
          {renderInline(line, `${keyBase}-l${index}`)}
        </Fragment>
      ))}
    </p>
  );
}

function renderListItem(item: MarkdownListItem, keyBase: string): ReactNode {
  const lines = item.text.split("\n");
  return (
    <li key={keyBase}>
      {lines.map((line, index) => (
        <Fragment key={`${keyBase}-l${index}`}>
          {index > 0 && <br />}
          {renderInline(line, `${keyBase}-l${index}`)}
        </Fragment>
      ))}
      {item.children.length > 0 && renderList(item.children, false, 1, `${keyBase}-sub`)}
    </li>
  );
}

function renderList(items: MarkdownListItem[], ordered: boolean, start: number, keyBase: string): ReactNode {
  const children = items.map((item, index) => renderListItem(item, `${keyBase}-${index}`));
  if (ordered) {
    return (
      <ol key={keyBase} start={start > 1 ? start : undefined}>
        {children}
      </ol>
    );
  }
  return <ul key={keyBase}>{children}</ul>;
}

function renderTable(block: Extract<MarkdownBlock, {kind: "table"}>, keyBase: string): ReactNode {
  const align = (index: number) => block.align[index] ?? undefined;
  return (
    <div className="markdown-table-wrap" key={keyBase}>
      <table className="markdown-table">
        <thead>
          <tr>
            {block.head.map((cell, index) => (
              <th key={index} style={{textAlign: align(index)}}>
                {renderInline(cell, `${keyBase}-h${index}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex} style={{textAlign: align(cellIndex)}}>
                  {renderInline(cell, `${keyBase}-r${rowIndex}c${cellIndex}`)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function renderBlock(block: MarkdownBlock, keyBase: string): ReactNode {
  switch (block.kind) {
    case "heading": {
      const Tag = `h${Math.min(block.level + 2, 6)}` as "h3" | "h4" | "h5" | "h6";
      return (
        <Tag key={keyBase} className={`markdown-heading markdown-heading-${block.level}`}>
          {renderInline(block.text, keyBase)}
        </Tag>
      );
    }
    case "paragraph":
      return renderParagraph(block.text, keyBase);
    case "code":
      return (
        <pre key={keyBase} className="markdown-code">
          {block.lang && <span className="markdown-code-lang">{block.lang}</span>}
          <code>{block.code}</code>
        </pre>
      );
    case "list":
      return renderList(block.items, block.ordered, block.start, keyBase);
    case "quote":
      return (
        <blockquote key={keyBase} className="markdown-quote">
          {block.children.map((child, index) => renderBlock(child, `${keyBase}-${index}`))}
        </blockquote>
      );
    case "rule":
      return <hr key={keyBase} className="markdown-rule" />;
    case "table":
      return renderTable(block, keyBase);
  }
}

/**
 * Markdown 正文渲染入口。
 * 空内容不渲染任何东西（免得气泡里出现一个空行）。
 *
 * 用 `memo` 包住：解析一次的输出只取决于 `content`。流式输出时父级每收到一个
 * 增量就会重渲染整列气泡，没有这层比较的话，每条**历史**消息都要重新解析一遍
 * Markdown——那是 O(消息数 × token 数) 的纯 CPU 开销。
 */
export const Markdown = memo(function Markdown({
  content,
  onWordDownload,
  onArtifactDownload,
}: {
  content: string;
  onArtifactDownload?: ArtifactDownload;
  onWordDownload?: (conversationId: string, messageId: string) => void;
}) {
  const text = content ?? "";
  if (!text.trim()) return null;
  const blocks = parseMarkdown(text);
  if (!blocks.length) return null;
  return (
    <WordDownloadContext.Provider value={onWordDownload}>
      <ArtifactDownloadContext.Provider value={onArtifactDownload}>
        <div className="markdown">{blocks.map((block, index) => renderBlock(block, `m${index}`))}</div>
      </ArtifactDownloadContext.Provider>
    </WordDownloadContext.Provider>
  );
});
