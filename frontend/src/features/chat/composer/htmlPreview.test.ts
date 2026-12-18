import {beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../../../api";
import {
  buildHtmlPreview,
  buildWorkspaceHtmlPreview,
  dataUrlForBytes,
  mimeTypeForPath,
  resolveWorkspacePath,
} from "./htmlPreview";

beforeEach(() => {
  localStorage.clear();
});

describe("工作区 HTML 预览", () => {
  it("相对引用解析成工作区路径，远程地址与 data URL 保持原样", () => {
    expect(resolveWorkspacePath("reference/page.html", "style.css")).toBe("reference/style.css");
    expect(resolveWorkspacePath("reference/page.html", "./img/logo.png")).toBe("reference/img/logo.png");
    expect(resolveWorkspacePath("reference/page.html", "../assets/logo.png")).toBe("assets/logo.png");
    expect(resolveWorkspacePath("reference/page.html", "/root.txt")).toBe("root.txt");
    expect(resolveWorkspacePath("reference/page.html", "https://cdn.example/a.js")).toBeNull();
    expect(resolveWorkspacePath("reference/page.html", "data:image/png;base64,AA==")).toBeNull();
    expect(resolveWorkspacePath("reference/page.html", "#anchor")).toBeNull();
  });

  it("按扩展名给 data URL 选 MIME", () => {
    expect(mimeTypeForPath("a/b/style.css")).toBe("text/css");
    expect(mimeTypeForPath("logo.PNG")).toBe("image/png");
    expect(mimeTypeForPath("font.woff2")).toBe("font/woff2");
    expect(mimeTypeForPath("archive.bin")).toBe("application/octet-stream");
    expect(dataUrlForBytes(new TextEncoder().encode("hi"), "text/plain")).toBe("data:text/plain;base64,aGk=");
  });

  it("把脚本、样式、图片内联进 srcDoc，远程资源不动", async () => {
    const load = vi.spyOn(api, "workspaceFile").mockImplementation(async (_id, path) => {
      if (path === "reference/theme.css") {
        return new Blob([".hero { background: url('logo.png'); }"], {type: "text/css"});
      }
      if (path === "reference/logo.png" || path === "assets/logo.png") {
        return new Blob([new Uint8Array([137, 80, 78, 71])], {type: "image/png"});
      }
      if (path === "reference/app.js") {
        return new Blob(["console.log(1)"], {type: "text/javascript"});
      }
      throw new Error(`unexpected ${path}`);
    });

    const html = `<!doctype html><html><head>
      <link rel="stylesheet" href="theme.css">
      <style>.hero { background: url("logo.png"); }</style>
    </head><body>
      <img src="../assets/logo.png">
      <img src="https://cdn.example/remote.png">
      <script src="app.js"></script>
      <a href="https://example.com">docs</a>
    </body></html>`;

    const output = await buildWorkspaceHtmlPreview("agent-1", "reference/page.html", html);

    expect(load).toHaveBeenCalledWith("agent-1", "reference/theme.css");
    expect(load).toHaveBeenCalledWith("agent-1", "reference/app.js");
    expect(load).toHaveBeenCalledWith("agent-1", "assets/logo.png");
    expect(output).toContain('<meta charset="utf-8">');
    expect(output).toContain('<base target="_blank">');
    expect(output).not.toContain('href="theme.css"');
    expect(output).not.toContain('src="app.js"');
    expect(output).toContain('src="data:image/png;base64,');
    expect(output).toContain('src="https://cdn.example/remote.png"');
    expect(output).toContain('href="https://example.com"');

    const cssData = /href="data:text\/css;base64,([^"]+)"/.exec(output)?.[1];
    expect(cssData).toBeTruthy();
    const css = atob(cssData ?? "");
    expect(css).toContain('url("data:image/png;base64,');
    expect(output).toContain("data:image/png;base64,");
  });

  it("没有本地资源加载器时保留相对引用，并用 baseUrl 作为基准", async () => {
    const output = await buildHtmlPreview(
      "pages/about.html",
      '<html><head></head><body><img src="img/logo.png"></body></html>',
      null,
      "https://example.com/about",
    );
    expect(output).toContain('<base target="_blank" href="https://example.com/about">');
    expect(output).toContain('src="img/logo.png"');
  });
});
