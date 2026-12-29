# PPT 多元素排版

## 创建与兼容

先用 `ppt.storyboard` 传入 topic、points、audience、occasion 和 minutes。返回的 design_plan 包含建议主题、色板、比例、字号和逐页设计。可以用 theme 覆盖场景推荐。规划里的 text 和 notes 是草案，交付前需要根据材料写出实际内容。

`ppt.template_list` 的 designs 列出多元素版式。layouts 保留原有 50 种布局。调用 `ppt.create_deck` 时，design 或 blocks 优先于旧 layout。仅传旧 layout 时沿用双框排版。未指定上述字段时按标题、页序和段落数量推断。普通 `ppt.create` 保持兼容。

```json
{
  "theme": "navy",
  "aspect_ratio": "16:9",
  "slides": [
    {
      "title": "会议纪要中的待确认事项",
      "text": "以下是虚构示例",
      "design": "example",
      "blocks": [
        {"heading": "会议原话（虚构）", "body": "周五讨论上线日期，小林负责整理反馈。"},
        {"heading": "纪要草稿", "body": "小林整理反馈。团队周五讨论上线日期，具体上线时间待确认。"}
      ],
      "notes": "请听众指出讨论日期和上线日期的区别。"
    }
  ]
}
```

每页都要传 title 和 text。指定 blocks 后，页面正文只使用 blocks，可传 1 到 6 个内容块，heading 可省略。cover 适合短副标题，comparison 和 example 适合两组内容，columns 适合两到三个并列观点，rows 适合标签及说明，steps 适合有序动作，timeline 适合将日期放在 heading 中，focus 用于强调结论。

## 内容提炼和改稿

普通文本默认按换行、标题和句子提取可见信息。超出该版式容量时，工具会将完整原文追加到讲稿。结构化 blocks 默认不精简。condense=false 保留完整内容，内容过多时可能退回行式布局。涉及必须展示的金额、限制条件和安全提示时，建议显式提供精简后的 blocks。超长正文应先由专家拆分，工具不会自动改变页数。

使用 `ppt.read` 获取正文后，可调用 `ppt.regenerate_slide` 传入 page 和 replacements，例如 `[{"original":"纪要草稿","replacement":"待复核的纪要"}]`。original 必须唯一匹配该页一个非标题正文框的完整文本。同一框不能重复修改，不能同时传 text。标题用 title 修改。可用 edits 批量处理不同页。

最后通过 `ppt.validate` 核对页数、比例和讲稿，再查看渲染结果。几何检查不能衡量内容是否充分。
