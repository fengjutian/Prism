import {describe, expect, it} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
import {RichMarkdown as Markdown, parseMarkdown, safeUrl} from "@prism/ui";

function render(content: string): string {
  return renderToStaticMarkup(<Markdown content={content} />);
}

describe("Markdown 块级解析", () => {
  it("标题按层级拆开", () => {
    const blocks = parseMarkdown("## 会议纪要\n正文");
    expect(blocks[0]).toEqual({kind: "heading", level: 2, text: "会议纪要"});
    expect(blocks[1]).toEqual({kind: "paragraph", text: "正文"});
  });

  it("围栏代码块连同语言一起取出", () => {
    const blocks = parseMarkdown("```python\nprint(1)\n```");
    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toEqual({kind: "code", lang: "python", code: "print(1)"});
  });

  it("无序与有序列表分开识别", () => {
    const blocks = parseMarkdown("- 一项\n- 两项\n\n1. 第一\n2. 第二");
    expect(blocks[0]?.kind).toBe("list");
    expect(blocks[0]).toMatchObject({ordered: false});
    expect(blocks[1]).toMatchObject({ordered: true, start: 1});
  });

  it("缩进列表还原成嵌套结构", () => {
    const blocks = parseMarkdown("- 外层\n  - 内层");
    const list = blocks[0];
    expect(list?.kind).toBe("list");
    if (list?.kind !== "list") return;
    expect(list.items[0]?.children[0]?.text).toBe("内层");
  });

  it("表格拆成表头与数据行", () => {
    const blocks = parseMarkdown("| 事项 | 负责人 |\n| --- | --- |\n| 周报 | 小王 |");
    const table = blocks[0];
    expect(table?.kind).toBe("table");
    if (table?.kind !== "table") return;
    expect(table.head).toEqual(["事项", "负责人"]);
    expect(table.rows).toEqual([["周报", "小王"]]);
  });

  it("引用块递归解析内部内容", () => {
    const blocks = parseMarkdown("> 引用一行");
    expect(blocks[0]?.kind).toBe("quote");
  });

  it("分隔线独立成块", () => {
    expect(parseMarkdown("---")[0]?.kind).toBe("rule");
  });
});

describe("链接地址白名单", () => {
  it("放行 http/https/mailto 与站内相对路径", () => {
    expect(safeUrl("https://example.com/a")).toBe("https://example.com/a");
    expect(safeUrl("http://example.com")).toBe("http://example.com");
    expect(safeUrl("mailto:a@example.com")).toBe("mailto:a@example.com");
    expect(safeUrl("/agents")).toBe("/agents");
    expect(safeUrl("#top")).toBe("#top");
  });

  it("拦截 javascript: 与 data: 这类伪协议", () => {
    expect(safeUrl("javascript:alert(1)")).toBeNull();
    expect(safeUrl("data:text/html;base64,PHNjcmlwdD4=")).toBeNull();
    expect(safeUrl("vbscript:msgbox(1)")).toBeNull();
  });
});

describe("Markdown 渲染", () => {
  it("表格紧跟说明段落时也能渲染", () => {
    const html = render("**仪式历法**：\n| 仪式 | 时间 |\n|---|---|\n| 秦淮灯会 | 元宵 |");
    expect(html).toContain("<p><strong>仪式历法</strong>：</p>");
    expect(html).toContain("<th>仪式</th>");
    expect(html).toContain("<td>秦淮灯会</td>");
  });

  it("粗体与斜体渲染成元素而不是原样文本", () => {
    const html = render("**已确认决策** 与 *待确认*");
    expect(html).toContain("<strong>已确认决策</strong>");
    expect(html).toContain("<em>待确认</em>");
    expect(html).not.toContain("**");
  });

  it("删除线、行内代码、围栏代码块都有对应结构", () => {
    const html = render("~~废弃~~ 与 `run()`\n\n```js\nconst a=1;\n```");
    expect(html).toContain("<del>废弃</del>");
    expect(html).toContain("<code>run()</code>");
    expect(html).toContain("markdown-code");
    expect(html).toContain("const a=1;");
  });

  it("列表渲染成 ul / ol", () => {
    const html = render("- 一项\n- 两项");
    expect(html).toContain("<ul>");
    expect(html).toContain("一项");
  });

  it("表格渲染出表头与单元格", () => {
    const html = render("| 事项 | 负责人 |\n| --- | --- |\n| 周报 | 小王 |");
    expect(html).toContain("<table");
    expect(html).toContain("<th");
    expect(html).toContain("小王");
  });

  it("安全协议的链接是可点击的锚点", () => {
    const html = render("[文档](https://example.com/doc)");
    expect(html).toContain('href="https://example.com/doc"');
    expect(html).toContain('rel="noopener noreferrer nofollow"');
  });

  it("危险协议的链接只留文字，不给可点击入口", () => {
    const html = render("[点我](javascript:alert(1))");
    expect(html).not.toContain("<a ");
    expect(html).not.toContain("javascript:");
    expect(html).toContain("点我");
  });

  it("原始 HTML 当普通文本显示，不生成元素", () => {
    const html = render("<script>alert(1)</script>");
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("图片只放行 http(s) 来源", () => {
    expect(render("![图](https://example.com/a.png)")).toContain("<img");
    expect(render("![图](javascript:alert(1))")).not.toContain("<img");
  });

  it("空内容不渲染任何东西", () => {
    expect(render("   ")).toBe("");
  });
});
