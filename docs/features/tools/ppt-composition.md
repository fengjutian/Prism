# PPT 多元素排版

## 文案、参考模板与放映

`ppt.create_deck` 默认精简普通标题、正文和 blocks 中的常见套话，例如将“综上所述，交付时间不晚于 12 月 30 日”改为“交付时间不晚于 12 月 30 日”。它不改讲稿、引号内的内容、网址及手工排版页面。需要逐字保留时在全稿或单页传 `polish=false`。visual_plan.polished_input_pages 记录拆页前的修改页码。

传入 `template_artifact_id` 引用有权读取的 PPTX。未指定尺寸时使用参考稿的比例。首页参考封面，其余页按正文框数量和页序匹配。单页可指定从 1 开始的 `template_page`。结构匹配时复制位置、字号、对齐、边距和纯色填充，结构不匹配时保留新内容布局。需要 Logo 时从 ppt.extract_theme 返回的 brand_image_candidates 选择 template_logo_sha256。不会复制旧稿正文、备注、外部链接或整个母版。

全稿或单页可以设置 transition（none、fade、wipe、push）和 build（none、auto、appear）。默认静态。auto 跳过封面、密集页面和辅助标题，appear 按对象顺序点击显示。使用 PowerPoint 放映查看效果，PDF 预览只显示静态画面。

## 高级图表与架构图

在 slides[].visual 或自由排版元素中使用以下 kind。ppt.chart_from_excel 同样支持这八种图表。

| kind | 数据约定 |
| --- | --- |
| area、stacked、radar、doughnut | 普通 categories 和 series。雷达图至少三个分类，圆环图限单系列非负数 |
| combo | 至少两个同单位系列，最后一组为折线，其余为柱，共用数值轴 |
| waterfall | 单系列的首值是期初余额，后续为带符号增减，系列名用作自动追加的期末标签。以可编辑的堆积柱模拟，修改原始增减值后需重新生成 |
| scatter、bubble | categories 填数值 X，values 填 Y，气泡图还需等长的正数 sizes。Excel 气泡表按 X、Y、大小三列排列 |

自动布局中，架构页可逐行输入“入口 → API → 数据库”和“入口 → 队列 → 数据库”。相同层级的同名节点会合并。也可传入以下可编辑结构。每层最多五个节点，支持二至五层，节点名称全局唯一。links 只连接相邻层，省略时等长两层按顺序配对，其余相邻层全连接。

```json
{
  "title": "服务架构",
  "text": "",
  "transition": "fade",
  "visual": {
    "kind": "architecture",
    "layers": [["入口"], ["查询服务", "写入服务"], ["数据存储"]],
    "links": [
      {"source": "入口", "target": "查询服务"},
      {"source": "入口", "target": "写入服务"},
      {"source": "查询服务", "target": "数据存储"},
      {"source": "写入服务", "target": "数据存储"}
    ]
  }
}
```

## 默认规划和渲染复核

`ppt.storyboard` 根据场合、受众和主题生成设计方案。`ppt.create_deck` 也能直接根据首页标题选择主题，按正文中的日期、步骤、输入输出和前后对比选择版式。连续两页使用普通分栏后，下一页同类内容改用行式排版。需要系统按最终正文重新规划时，请传递故事板的 theme，并省略逐页 design 或设为 auto。明确指定的 design、品牌偏好和固定图文页不会被默认返工改写。保留旧版 layout 时请设置 preserve_layout=true。

系统按封面标题和服务器本地时间命名 PPTX，例如「项目进展_2026-12-30_1430.pptx」。缺少标题时取首页首段文字或工具名。ppt.create 和 ppt.create_deck 用 LibreOffice 全页检查，每批最多 6 页。variants=1 仅关闭多方案比较。默认自动选版对不达标的可换版页最多尝试两种替代布局，再尝试一次局部修复。保持锁定页不变，技术分下降或新增阻断问题时回退。默认不调用外部模型。

查看 validation.review_batches、pages、revision_pages 和 delivery_status。每页技术分和启用的视觉评分均须达到 90，完整覆盖所有页且没有阻断项才可交付。quality_score 为技术平均分与可用视觉分的较低值。标题数量和列表不符（item_count）或编号异常（list_sequence）每项扣 20 分。仅检查可识别的列表，不核实外部事实。renderer_unavailable、render_failed 或独立评审缺少模型时只能保存草稿。仅在 passed=true 且 delivery_status=ready 时交付。修正 draft 后使用 ppt.finalize 重新验收。

## 设计方向、素材和跨页评审

故事板和创建工具都接受 brand。可传 style（executive、editorial、technology、training、launch、research）、density（compact、balanced、spacious）、imagery（photo、illustration、native）、avoid_dark、avoid_cards。具体主题和手工指定布局优先。density 影响动态分栏文字大小，avoid_dark 约束自动选取的主题，封面和结束页仍可能使用反色。使用 ppt.extract_theme 可取得参考稿的 suggested_profile（色板和可识别的字体）。审核后通过 ppt.save_design 保存，use_memory=true 读取。

```json
{
  "directions": 2,
  "brand": {"density": "balanced", "imagery": "native"},
  "slides": [
    {"title": "经营分析", "text": "季度回顾"},
    {"title": "销量趋势", "text": "Q1: 120\nQ2: 148"},
    {"title": "产能变化", "text": "2倍\n示例产线在同一统计周期内的产能对比"}
  ]
}
```

- visual_plan.direction 描述设计方向，assets 逐页列出原生图示、图表、图文或配图建议。标题含销量、营收等数据语义且正文是同单位的分类数值时可自动生成可编辑图表。简短流程和架构清单可生成原生示意图。单一指标和长短差异较大的两段正文可生成非对称分栏。需要指定精确关系、系列或单位时请直接传 visual。
- brand.assets 中 cover 和与标题完全相同的别名可自动绑定到没有固定布局的短文本页，按原有产物权限读取。imagery=native 禁用自动图片绑定。图片生成由 Agent 按授权使用 media.generate_image，创建工具本身不会调用图片服务。
- directions 取 1 至 3，默认 1。启用渲染评审时，2 或 3 会先比较首页及一张可选正文页，用阻断数和技术分排序，同分保留首选。独立视觉评审可额外为各方案评分。variants 控制逐页换版次数，独立于整套方向数。未启用渲染或 preserve_layout=true 时不比较方向。
- 配置独立视觉模型且明确传 independent=true 时，模型评审逐页预览和最终整套缩略图。validation.deck_review 包含一致性、节奏、叙事评分及 revise 页码。单项低于 90、存在待改页或逐页仍需修改时不通过视觉验收。模型只返回受限评分与动作。repairs 列出自动调整的字号层级、对齐和文字适配。需要改写或替换材料时保留原文，由 Agent 结合原材料复核。
- 在 backend 目录运行 `python -m pytest tests/tooling/test_deck_art.py -s`。八类样例覆盖发布会、技术方案、年度总结、经营分析、培训、商业计划、项目进度和学术研究。安装 LibreOffice 后还会输出合并样稿的渲染耗时、技术分、连续重复布局次数、返工页及逐页问题，在 pytest 临时目录写入 deck-benchmark.json。

## 第五至九阶段的调用方式

- `ppt.content_reduce` 接收 text、max_points，返回原文摘句和完整 notes。数字、风险和限制可能使结果超出目标条数，检查 exceeds_target。设置 independent=true 可请求独立模型摘句。
- `ppt.create_deck` 默认按页面比例和 brand.density 拆分过密的自动布局文字页。auto_split=false 固定页数，true 显式按文字长度和块数分页。cover、visual、layout、elements 与 preserve_layout 受保护。自由排版的 box 依次为相对页面的左、上、宽、高，最多 20 个，不能重叠，纵向范围 0.20 到 0.94。
- `ppt.storyboard` 的 narrative 表示叙事结构。image_jobs 给出封面和案例配图的生成参数，授权的 media.generate_image 返回图片产物后，将其 ID 绑定到 brand.assets.page_1 等对应键。图片服务不可用时使用原生版式。ppt.template_list.styles 列出八种风格，consulting 和 analytics 支持四象限版式。
- 创建、校验与定稿的 reference_text 可按行提供“2026收入：30万元”等依据，按指标、单位、时间范围匹配文本和分类图表。evidence.unverified 表示未匹配，缺少参考资料时不推断真伪。dimensions 和 dimension_weights 给出八项规则评分和权重，不代表人工或外部事实背书。
- 从整稿预览进入全页缩略图，选页后将要求填入聊天框，确认后发送。ppt.regenerate_slide.edits 支持纯文本页传入 redesign 和完整 text，例如 [{"page":2,"redesign":"steps","text":"准备\\n执行"}]。复杂页用 replacements 保留原图表。修改输出新副本。
- `ppt.icon_library` 支持 query、offset、limit。更新 Lucide 依赖后在仓库根运行 `node scripts/build_ppt_icons.mjs`。插图用授权的 `media.generate_image` 生成后引用，素材别名通过 brand.assets 映射到图片产物 ID。读取时重新校验权限。
- `ppt.layout_candidates` 仅预估版式。create_deck 传 variants=2 或 3 会通过 LibreOffice 实际渲染。封面和固定图文布局不参与换版。validation.selected 按页返回从 0 起的方案编号，技术评分下降或出现新阻断问题时回退。
- 以租户 ID 为键配置环境变量 `PPT_REVIEW_MODELS='{"default":"vision-route"}'`，值为有视觉能力且区别于执行模型的路由。independent=true 会将预览图或摘句原文提交给该模型，遵守租户的数据使用要求。未指定 variants 时尝试为低分、存在阻断或建议修改的页面重新选版。未配置时仅做技术和适配度评分。候选评审不替代最终文件验收。
- `ppt.save_design` 写入当前用户的完整 profile，需审批。字段包括 theme、palette（背景、正文、强调色，六位十六进制，不带井号）、font、footer、logo_artifact_id、preferred_design、assets。用 `ppt.design_memory` 读取，传 forget=true 给保存工具可删除。create_deck 通过 use_memory=true 启用，brand 可单次覆盖。这是个人偏好，未设置全组织强制策略。

示例

```json
{
  "brand": {"palette":["F7F8FA","122241","146B63"]},
  "slides": [{
    "title":"核对会议纪要","text":"","notes":"先核对负责人和日期。",
    "elements":[
      {"kind":"icon","icon":"shield","box":[0.08,0.34,0.14,0.24]},
      {"kind":"text","text":"逐项确认负责人和截止日期","size":26,"box":[0.26,0.35,0.66,0.22]}
    ]
  }]
}
```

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
4. `ppt.finalize` 默认只做技术检查。需要视觉门槛时传 require_vision=true、当前文件 source_sha256 和覆盖全稿的 reviews。每页至少 90 分且 action 为 none，技术验收也通过后才交付。无视觉模型时仅能声明技术检查结果。
