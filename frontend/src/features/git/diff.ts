/** 统一 diff 的解析：把 `git diff` 的文本切成能着色、带行号的行。
 *
 * 只做「看得懂」这一层：不改写内容、不做语法高亮，也不猜测二进制以外的格式。
 * 后端已把单文件差异限制在 2MB 内（`_DIFF_MAX_BYTES`），渲染量再由调用方兜住。
 */

export type DiffLineKind = "add" | "del" | "context" | "note";

export interface DiffLine {
  kind: DiffLineKind;
  /** 旧文件行号；新增行为 null。 */
  old: number | null;
  /** 新文件行号；删除行为 null。 */
  new: number | null;
  /** 去掉前导 `+` / `-` / 空格之后的内容。 */
  text: string;
}

export interface DiffHunk {
  /** `@@ -1,3 +1,4 @@` 这一行原样保留（后面常跟着函数签名）。 */
  header: string;
  lines: DiffLine[];
}

export interface ParsedDiff {
  hunks: DiffHunk[];
  /** `Binary files ... differ`：没有可读的文本差异。 */
  binary: boolean;
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

/** 文件级头部（`diff --git`、`index`、`---`、`+++` …）不重复展示：页面自己画。 */
const FILE_HEADERS = [
  "diff --git ",
  "index ",
  "old mode ",
  "new mode ",
  "deleted file mode ",
  "new file mode ",
  "similarity index ",
  "dissimilarity index ",
  "rename from ",
  "rename to ",
  "copy from ",
  "copy to ",
  "--- ",
  "+++ ",
];

export function parseUnifiedDiff(raw: string): ParsedDiff {
  const hunks: DiffHunk[] = [];
  let binary = false;
  let hunk: DiffHunk | null = null;
  let oldLine = 0;
  let newLine = 0;

  // 末尾那个换行会产生一个空元素；中间的 `""` 才是「内容为空白的上下文行」。
  const text = raw.endsWith("\n") ? raw.slice(0, -1) : raw;
  for (const line of text.split(/\r?\n/)) {
    const match = HUNK.exec(line);
    if (match) {
      oldLine = Number(match[1]);
      newLine = Number(match[3]);
      hunk = {header: line, lines: []};
      hunks.push(hunk);
      continue;
    }
    if (!hunk) {
      if (line.startsWith("Binary files ") || line.startsWith("GIT binary patch")) binary = true;
      continue;
    }
    // 一个文件结束、下一个文件开始：回到「只看头部」的状态。
    if (line.startsWith("diff --git ")) {
      hunk = null;
      continue;
    }
    if (line.startsWith("\\")) {
      hunk.lines.push({kind: "note", old: null, new: null, text: line});
      continue;
    }
    if (line.startsWith("+")) {
      hunk.lines.push({kind: "add", old: null, new: newLine, text: line.slice(1)});
      newLine += 1;
      continue;
    }
    if (line.startsWith("-")) {
      hunk.lines.push({kind: "del", old: oldLine, new: null, text: line.slice(1)});
      oldLine += 1;
      continue;
    }
    if (FILE_HEADERS.some((prefix) => line.startsWith(prefix))) continue;
    // 上下文行以空格开头；有的工具会把空行末尾那一个空格吃掉。
    hunk.lines.push({
      kind: "context",
      old: oldLine,
      new: newLine,
      text: line.startsWith(" ") ? line.slice(1) : line,
    });
    oldLine += 1;
    newLine += 1;
  }

  return {hunks, binary};
}

/** hunk 头也是渲染行，打平后交给列表直接画。 */
export type DiffRow = {kind: "hunk"; text: string} | DiffLine;

export function flattenDiff(parsed: ParsedDiff): DiffRow[] {
  const rows: DiffRow[] = [];
  for (const hunk of parsed.hunks) {
    rows.push({kind: "hunk", text: hunk.header});
    for (const line of hunk.lines) rows.push(line);
  }
  return rows;
}
