import {describe, expect, it} from "vitest";
import {
  fileAccent,
  formatJsonl,
  formatPreviewContent,
  isJsonlFile,
  isTextFile,
  languageLabel,
  looksBinary,
  workspaceFileKind,
  workspaceLanguage,
} from "./workspaceFileKind";

describe("工作目录文件类型判断", () => {
  it("常见源码/配置/文档按文本打开", () => {
    expect(isTextFile("src/main.ts")).toBe(true);
    expect(isTextFile("package.json")).toBe(true);
    expect(isTextFile("README.md")).toBe(true);
    expect(isTextFile(".gitignore")).toBe(true);
    expect(isTextFile("Dockerfile")).toBe(true);
    expect(isTextFile("scripts/run.ps1")).toBe(true);
  });

  it("图片走图片预览，二进制不塞进编辑器", () => {
    expect(workspaceFileKind("assets/logo.png")).toBe("image");
    expect(workspaceFileKind("dist/app.zip")).toBe("unknown");
    expect(workspaceFileKind("notes.txt")).toBe("text");
  });

  it("按扩展名挑 Monaco 语言，未知扩展名退回纯文本", () => {
    expect(workspaceLanguage("App.tsx")).toBe("typescript");
    expect(workspaceLanguage("settings.yaml")).toBe("yaml");
    expect(workspaceLanguage("Dockerfile")).toBe("dockerfile");
    expect(workspaceLanguage("archive.xyz")).toBe("plaintext");
    expect(languageLabel("typescript")).toBe("TypeScript");
    expect(languageLabel("unknown-lang")).toBe("unknown-lang");
  });

  it("JSONL / NDJSON 作为带 JSON 高亮的文本文件", () => {
    expect(isTextFile("manifest.jsonl")).toBe(true);
    expect(isTextFile("events.ndjson")).toBe(true);
    expect(workspaceLanguage("manifest.jsonl")).toBe("json");
    expect(workspaceLanguage("events.ndjson")).toBe("json");
    expect(isJsonlFile("manifest.jsonl")).toBe(true);
    expect(isJsonlFile("manifest.json")).toBe(false);
  });

  it("JSONL 每行格式化成独立 JSON，坏行原样保留", () => {
    const formatted = formatJsonl('{"a":1,"b":[1,2]}\n\nnot-json\n{"c":3}\n');
    expect(formatted).toContain('{\n  "a": 1,\n  "b": [\n    1,\n    2\n  ]\n}');
    expect(formatted).toContain("not-json");
    expect(formatted.split("\n\n")).toHaveLength(3);
    expect(formatPreviewContent("manifest.jsonl", '{"a":1}')).toBe('{\n  "a": 1\n}');
    expect(formatPreviewContent("manifest.json", '{"a":1}')).toBe('{"a":1}');
  });

  it("HTML 源码按层级格式化，内联内容与脚本保持原样", () => {
    const source =
      '<!doctype html><html><head><meta charset="utf-8"><title>T</title></head><body><main><h1>Hello</h1><p>Hi <b>there</b></p><script>const a=1;</script></main></body></html>';
    const formatted = formatPreviewContent("page.html", source);
    expect(formatted).toContain("<!DOCTYPE html>");
    expect(formatted).toContain('  <head>\n    <meta charset="utf-8">\n    <title>T</title>\n  </head>');
    expect(formatted).toContain("      <h1>Hello</h1>");
    expect(formatted).toContain("      <p>Hi <b>there</b></p>");
    expect(formatted).toContain("      <script>const a=1;</script>");
    expect(formatPreviewContent("manifest.json", '{"a":1}')).toBe('{"a":1}');
  });

  it("文件图标按语言分组", () => {
    expect(fileAccent("App.tsx")).toBe("ws-icon-code");
    expect(fileAccent("package.json")).toBe("ws-icon-data");
    expect(fileAccent("theme.css")).toBe("ws-icon-style");
    expect(fileAccent("README.md")).toBe("ws-icon-doc");
    expect(fileAccent("run.sh")).toBe("ws-icon-shell");
  });

  it("前 8 KB 出现 NUL 字节就当二进制", () => {
    expect(looksBinary(new TextEncoder().encode("hello"))).toBe(false);
    expect(looksBinary(new Uint8Array([104, 105, 0, 1]))).toBe(true);
    // 8 KB 之后的 NUL 不影响判断（超大二进制由大小上限兜底）。
    const late = new Uint8Array(9000).fill(65);
    late[8500] = 0;
    expect(looksBinary(late)).toBe(false);
  });
});
