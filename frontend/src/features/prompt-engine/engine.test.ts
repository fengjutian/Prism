import {expect, it} from "vitest";
import {translatorFor} from "../../preferences/translator";
import {enhancePrompt, analyzePrompt} from "./engine";

it("uses coverage regardless of length", () => {
  const source = "目标：分析。面向管理层。根据附件，先统计再比较。输出表格。验收逐项核对。缺失标待确认。";
  expect(enhancePrompt(source).prompt).toBe(source);
  expect(analyzePrompt("请分析销售额。".repeat(50)).suggestions.map((x) => x.id)).toContain("acceptance");
  expect(analyzePrompt("分析逐字复制风险").locked).toBe(false);
});
it.each(["", "/task now", "只输出 JSON", "原样返回", "最多三行", "No tables", "JSON only"])(
  "preserves %s",
  (source) => expect(enhancePrompt(source).prompt).toBe(source),
);
it("respects specific tasks and attachment context", () => {
  const result = enhancePrompt(
    "  投标书  ",
    {title: "生成一份 Word 文档", agent: "PPT 专家", hasAttachments: true},
    ["input", "method"],
  );
  expect(result.prompt).toMatch(/^ {2}投标书 {2}\n\n按招标条款/);
  expect(result.applied).toEqual(["method"]);
});
it("budgets whole additions and continues numbering", () => {
  const source = "1. abc\n2. def";
  const a = enhancePrompt(source, {}, ["method"]);
  expect(a.prompt).toContain("\n3. ");
  expect(enhancePrompt(source, {maxAddedChars: a.prompt.length - source.length - 1}, ["method"]).prompt).toBe(
    source,
  );
});
it("is stable across repeated runs in both locales", () => {
  for (const title of [
    "周报",
    "会议纪要",
    "投标响应",
    "合同审阅",
    "PPT",
    "流程图",
    "数据分析",
    "文档写作",
    "创作与校阅",
    "语言与翻译",
    "沟通与观察",
    "界面与交互",
    "运维排障",
    "工程与测试",
    "项目规划",
    "通用任务",
  ]) {
    for (const translate of [undefined, translatorFor("en")]) {
      const ctx = {title, translate};
      const a = enhancePrompt("abc", ctx);
      expect(enhancePrompt(a.prompt, ctx).applied, title).toEqual([]);
      const chat = enhancePrompt(title, {translate});
      expect(enhancePrompt(chat.prompt, {translate}).applied, title).toEqual([]);
    }
  }
});
