import {describe, expect, it} from "vitest";
import {
  fileAccent,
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
