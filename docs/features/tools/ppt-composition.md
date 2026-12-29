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

## 图片、图形与图表

每页可指定一个 visual 对象，不能与 blocks 同传。图表、图形和图标页的 text 会追加到备注，图片页的 text 作为可见正文。使用 `ppt.template_list` 返回的 visuals 获取选项。

- 图片可传 `{"kind":"image","picture_artifact_id":"图片产物ID","fit":"contain"}`。本地文件改用 picture 和已授权相对路径。cover 居中裁切，contain 完整显示。可先使用已授权的 `media.generate_image`，其注册取决于后端 MEDIA_IMAGE_BASE_URL、MEDIA_IMAGE_API_KEY、MEDIA_IMAGE_MODEL 配置。仅在安全配置中存放密钥。
- 图形可传 `{"kind":"flow","items":["准备","复核","发布"]}`。可选流程、时间线、架构、鱼骨、金字塔、矩阵、步骤和指标。
- 图标可传 `{"kind":"icons","items":[{"icon":"document","label":"纪要"},{"icon":"data","label":"数据"}]}`。
- 图表可传 `{"kind":"auto","categories":["Q1","Q2"],"series":[{"name":"示例","values":[10,12]}]}`。auto 用时间标签推断折线图，长标签或较多类别采用条形图，其余采用柱形图。饼图需显式指定 pie，限一个非负且合计大于零的系列。预览从临时副本移除受支持的图表工作簿并使用缓存，原件保留可编辑工作簿。

## 逐页视觉复检

1. 以同一 PPT 调用 `ppt.ai_review`，每批指定最多六个 pages。返回的 PNG 通过平台已有图片回传通道供支持图像的模型查看。review_request 含完整文件摘要、总页数和各项满分。收到工具结果不等同于模型看到图片。
2. 模型按实际看到的页面填写 reviews，包含 page、scores、reason、action。scores 按 composition、hierarchy、brevity、relevance、color、alignment、consistency、readability 分别给出整数分，满分依次为 20、15、15、15、10、10、10、5。评分是 Agent 报告，不是服务端独立视觉推理。
3. 以 PPT 的 artifact_id 调用 `ppt.auto_fix`，传入 render_check=true，支持 source_sha256、reviews 和 max_rounds（1 至 3）。align、fit、emphasize_title 可触发排版调整，rewrite 和 replace_image 需单独改稿。程序重新渲染并检查候选，任何页面技术得分下降或新增阻断问题都会放弃候选。针对返回的新文件重新检查 needs_vision 页。
4. `ppt.finalize` 默认只做技术检查。需要视觉门槛时传 require_vision=true、当前文件 source_sha256 和覆盖全稿的 reviews。每页至少 85 分且 action 为 none，技术验收也通过后才交付。无视觉模型时仅能声明技术检查结果。
