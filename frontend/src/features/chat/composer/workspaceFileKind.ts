import {artifactFilename, isImageArtifact} from "../../../shared/artifactMedia";
import {formatHtml} from "../../../shared/htmlFormat";

/** 右侧编辑器怎么展示这个文件。`unknown` 需要读一小段字节再猜。 */
export type WorkspaceFileKind = "image" | "text" | "unknown";

/** 纯文本扩展名；命中这些直接按 UTF-8 读，不走二进制探测。 */
const TEXT_EXTENSIONS = new Set([
  "txt",
  "text",
  "log",
  "md",
  "markdown",
  "mdx",
  "json",
  "jsonl",
  "ndjson",
  "jsonc",
  "json5",
  "yaml",
  "yml",
  "toml",
  "ini",
  "cfg",
  "conf",
  "env",
  "properties",
  "csv",
  "tsv",
  "xml",
  "html",
  "htm",
  "xhtml",
  "svg",
  "css",
  "scss",
  "sass",
  "less",
  "js",
  "jsx",
  "mjs",
  "cjs",
  "ts",
  "tsx",
  "mts",
  "cts",
  "py",
  "pyi",
  "go",
  "rs",
  "java",
  "kt",
  "kts",
  "scala",
  "c",
  "h",
  "cc",
  "cpp",
  "cxx",
  "hpp",
  "hh",
  "cs",
  "php",
  "rb",
  "swift",
  "m",
  "mm",
  "sql",
  "sh",
  "bash",
  "zsh",
  "fish",
  "ps1",
  "psm1",
  "bat",
  "cmd",
  "lua",
  "pl",
  "r",
  "dart",
  "vue",
  "svelte",
  "astro",
  "graphql",
  "gql",
  "proto",
  "tf",
  "hcl",
  "dockerfile",
  "gitignore",
  "gitattributes",
  "dockerignore",
  "editorconfig",
  "lock",
]);

/** 没有扩展名、但一定是文本的常见文件。 */
const TEXT_NAMES = new Set([
  "dockerfile",
  "makefile",
  "procfile",
  "gemfile",
  "rakefile",
  "cmakelists.txt",
  "license",
  "licence",
  "notice",
  "readme",
  "changelog",
  "authors",
  "contributors",
  ".gitignore",
  ".gitattributes",
  ".dockerignore",
  ".editorconfig",
  ".env",
  ".npmrc",
  ".nvmrc",
  ".prettierrc",
  ".eslintrc",
  ".babelrc",
  ".browserslistrc",
]);

/** Monaco 语言 id；没有对应语言时退回 plaintext（仍然可以查看/搜索）。 */
const LANGUAGE_BY_EXT: Record<string, string> = {
  ts: "typescript",
  tsx: "typescript",
  mts: "typescript",
  cts: "typescript",
  js: "javascript",
  jsx: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  json: "json",
  jsonl: "json",
  ndjson: "json",
  jsonc: "json",
  json5: "json",
  md: "markdown",
  markdown: "markdown",
  mdx: "markdown",
  css: "css",
  scss: "scss",
  sass: "scss",
  less: "less",
  html: "html",
  htm: "html",
  xhtml: "html",
  vue: "html",
  svelte: "html",
  astro: "html",
  xml: "xml",
  svg: "xml",
  yaml: "yaml",
  yml: "yaml",
  toml: "ini",
  ini: "ini",
  cfg: "ini",
  conf: "ini",
  env: "ini",
  properties: "ini",
  editorconfig: "ini",
  sh: "shell",
  bash: "shell",
  zsh: "shell",
  fish: "shell",
  ps1: "powershell",
  psm1: "powershell",
  bat: "bat",
  cmd: "bat",
  py: "python",
  pyi: "python",
  go: "go",
  rs: "rust",
  java: "java",
  kt: "kotlin",
  kts: "kotlin",
  scala: "scala",
  c: "c",
  h: "c",
  cc: "cpp",
  cpp: "cpp",
  cxx: "cpp",
  hpp: "cpp",
  hh: "cpp",
  cs: "csharp",
  php: "php",
  rb: "ruby",
  swift: "swift",
  sql: "sql",
  lua: "lua",
  pl: "perl",
  r: "r",
  dart: "dart",
  graphql: "graphql",
  gql: "graphql",
  proto: "protobuf",
  tf: "hcl",
  hcl: "hcl",
  dockerfile: "dockerfile",
  makefile: "makefile",
};

/** 状态栏里的语言名，比 Monaco 的 id 更适合直接展示。 */
const LANGUAGE_LABELS: Record<string, string> = {
  typescript: "TypeScript",
  javascript: "JavaScript",
  json: "JSON",
  markdown: "Markdown",
  css: "CSS",
  scss: "SCSS",
  less: "Less",
  html: "HTML",
  xml: "XML",
  yaml: "YAML",
  ini: "INI",
  shell: "Shell",
  powershell: "PowerShell",
  bat: "Batch",
  python: "Python",
  go: "Go",
  rust: "Rust",
  java: "Java",
  kotlin: "Kotlin",
  scala: "Scala",
  c: "C",
  cpp: "C++",
  csharp: "C#",
  php: "PHP",
  ruby: "Ruby",
  swift: "Swift",
  sql: "SQL",
  lua: "Lua",
  perl: "Perl",
  r: "R",
  dart: "Dart",
  graphql: "GraphQL",
  protobuf: "Protocol Buffers",
  hcl: "HCL",
  dockerfile: "Dockerfile",
  plaintext: "Plain Text",
};

function extensionOf(path: string): string {
  const name = artifactFilename(path).toLowerCase();
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1) : "";
}

/** HTML 走浏览器预览：源码和渲染结果可以来回切。 */
export function isHtmlFile(path: string): boolean {
  const name = artifactFilename(path).toLowerCase();
  return name.endsWith(".html") || name.endsWith(".htm") || name.endsWith(".xhtml");
}

export function isTextFile(path: string): boolean {
  const name = artifactFilename(path).toLowerCase();
  if (TEXT_NAMES.has(name)) return true;
  return TEXT_EXTENSIONS.has(extensionOf(name));
}

export function workspaceFileKind(path: string): WorkspaceFileKind {
  if (isImageArtifact(path)) return "image";
  if (isTextFile(path)) return "text";
  return "unknown";
}

export function workspaceLanguage(path: string): string {
  const name = artifactFilename(path).toLowerCase();
  if (name === "dockerfile" || name.endsWith(".dockerfile")) return "dockerfile";
  return LANGUAGE_BY_EXT[extensionOf(name)] ?? "plaintext";
}

/** JSON Lines / NDJSON 按行解析，每行一个独立 JSON 值。 */
export function isJsonlFile(path: string): boolean {
  const extension = extensionOf(path);
  return extension === "jsonl" || extension === "ndjson";
}

/** 把 JSONL 的每一行展开成格式化 JSON，无法解析的行原样保留。 */
export function formatJsonl(text: string): string {
  return text
    .split(/\r?\n/)
    .filter((line) => line.trim())
    .map((line) => {
      try {
        return JSON.stringify(JSON.parse(line), null, 2);
      } catch {
        return line;
      }
    })
    .join("\n\n");
}

/** 预览时先格式化 JSONL / HTML，其它文件原样返回。 */
export function formatPreviewContent(path: string, text: string): string {
  if (isJsonlFile(path)) return formatJsonl(text);
  if (isHtmlFile(path)) return formatHtml(text);
  return text;
}

export function languageLabel(language: string): string {
  return LANGUAGE_LABELS[language] ?? language;
}

/** 文件图标按语言分组，用少量颜色区分类型（与 VS Code 的资源管理器接近）。 */
export function fileAccent(path: string): string {
  const language = workspaceLanguage(path);
  if (language === "plaintext") {
    return isTextFile(path) ? "ws-icon-text" : "ws-icon-binary";
  }
  if (
    ["typescript", "javascript", "python", "go", "rust", "java", "kotlin", "c", "cpp", "csharp"].includes(
      language,
    )
  ) {
    return "ws-icon-code";
  }
  if (["json", "yaml", "ini", "hcl", "graphql", "protobuf"].includes(language)) {
    return "ws-icon-data";
  }
  if (["css", "scss", "less"].includes(language)) return "ws-icon-style";
  if (["html", "xml"].includes(language)) return "ws-icon-markup";
  if (["shell", "powershell", "bat"].includes(language)) return "ws-icon-shell";
  if (language === "markdown") return "ws-icon-doc";
  return "ws-icon-text";
}

/** 前 8 KB 有 NUL 字节就当二进制，避免把图片/压缩包塞进编辑器。 */
export function looksBinary(bytes: Uint8Array): boolean {
  const limit = Math.min(bytes.length, 8192);
  for (let index = 0; index < limit; index += 1) {
    if (bytes[index] === 0) return true;
  }
  return false;
}
