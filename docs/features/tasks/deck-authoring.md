# 做 PPT 任务（演示文稿）

> 对标对象：Octop `office-documents`；咨询/汇报类演示文稿的结构约定
> 状态：**P0 已实现，P2 预览已补**（16:9 母版由构建脚本生成 + 技能正文 + 专家包；`.pptx → Markdown` 只读预览与技能包 `.pptx` 资源白名单已实现）
> 目标版本：V1.3 P0
> 关联：[enterprise-tasks.md](enterprise-tasks.md)、[document-authoring.md](document-authoring.md)（共用的续写与校验机制）、
> [office-documents-skill.md](../tools/office-documents-skill.md)、[artifact-center.md](../execution/artifact-center.md)

## 1. 问题

`office.exec` 已经能生成 `.pptx`。但**能生成**和**能上会**之间隔着一整个设计层，实测会出四类问题。

1. **页面是「画」出来的，不是「排」出来的**。模型拿 `python-pptx` 的第一反应是
   `shapes.add_textbox(Inches(0.5), Inches(1.2), ...)` —— 用绝对坐标手工摆放每一块。
   结果：换一页字数就溢出边界，换台机器字体回退就错位，用户想改一个字就把框撑破。
2. **默认尺寸是 4:3**。`Presentation()` 不带模板时是 10 × 7.5 英寸（4:3），
   而所有现代汇报都是 16:9（13.333 × 7.5）。这个默认值不写进脚本，出来的就是老式投屏比例。
3. **中文字体设不对**。`python-pptx` 的 `font.name` 只写 `a:latin`，中文字符实际走 `a:ea`
   （东亚字体）。只设前者，中文会回落到默认字体——在同一份文件里表现为「标题是思源、
   正文是宋体」这种一眼假的效果，而模型在纯文本里**看不见**这个差异。
4. **看不见版面**。渲染 PNG 机制存在，但一次工具调用最多回灌 4 张图
   （`workspace_image_max_count`，`backend/app/core/config.py:659`）。
   一份 12 页的 PPT 一轮核不完，模型要么只核 4 页就声称「已逐页检查」，要么根本不核。

外加一个典型的失败模式：**满屏 bullet**。模型倾向于把口述内容全部堆到页面上，
因为它的训练信号奖励「信息完整」，而演示文稿的评分标准恰恰相反——一页一个论点。

## 2. 根因

### 2.1 PPT 的版式由「母版 + 版式 + 占位符」决定，绝对坐标绕过了这套体系

`python-pptx` 的正路是：

```python
deck = Presentation("template.pptx")      # 母版、主题色、字体、页脚都在里面
layout = deck.slide_layouts[1]            # 版式：标题 + 内容
slide = deck.slides.add_slide(layout)     # 占位符已按母版排好
slide.shapes.title.text = "…"             # 填占位符，不碰坐标
```

模型走的是另一条路：空 `Presentation()` + `add_textbox`。视觉上或许像，但**结构上不是 PPT**——
在 PowerPoint 里点「重设版式」会全部散架，编辑体验为零。这不是模型偷懒，
是因为「版式索引 → 长什么样」这层映射没有告诉它。

### 2.2 缺「一页一个论点」的约束，也缺「页数预算」

模型的默认策略是把内容铺满。要压住它，必须在技能里给出**可数的预算**：
页数、每页标题字数、每页正文行数、每页最多几个要点。可数的约束才能自检，
「简洁一点」这种话等于没说。

## 3. 方案

### 3.1 两段式：先定大纲，再逐页填

```text
1. 定大纲（回复里，不落文件）：受众、目的、时长、页数 → 每页一行「标题 + 一个论点」
2. 用户确认页数后开工（默认 8–12 页；超过 15 页要显式说明为什么）
3. 一次调用生成整份（PPT 的文本量小，通常一次装得下），或分两次（前半 / 后半）
4. 渲染关键页 → 回灌 → 自检 → 交付
```

**为什么 PPT 不像文档那样必然分批**：PPT 的文字量是文档的十分之一量级，
2048 token 的输出上限通常够一整份。分批的触发条件是**页数与图表数量**，不是字数。
真正需要分批的是「渲染核版面」，见 §3.5。

### 3.2 模板必须带母版，脚本必须用占位符

模板放在镜像里（与文档任务同一套位置约定）：

```text
/opt/oaos/templates/pptx/
  corp-16x9/     公司母版：主题色、标题字体、页脚（机密等级 + 页码）
  report-16x9/   汇报型：章节页 + 要点页 + 图表页 + 结尾页
  training-16x9/ 培训型：更多图文混排占位符
```

模板进镜像而不是进技能包，有一个具体原因：技能包资源白名单里**没有 `.pptx`**
（[skill-packages.md](../tools/skill-packages.md) §2 列的是 `.docx` / `.xlsx` 等）。
要让租户上传自己的母版，得先给白名单加一行 `.pptx`——这件事本身很小，
但要意识到它属于「放开一个上传后缀」，需要和复核上传体积上限一起做。

技能正文里要给出一张**版式索引表**（模板里每个 layout 的索引与用途），例如：

| 索引 | 版式 | 用途 | 占位符 |
|---|---|---|---|
| 0 | Title Slide | 封面 | 标题 / 副标题 |
| 1 | Title and Content | 要点页 | 标题 / 正文（多级） |
| 5 | Title Only | 图表页 | 标题（图表另加） |
| 6 | Blank | 自由版式 | 无（仅装饰） |

规则：

- **只用 0/1/5/6 四个版式**，其余版式在不同模板里索引不一致，写死会错位；
- **正文一律走正文占位符**（`slide.placeholders[1].text_frame`），
  只有图注、页码这类装饰元素允许 `add_textbox`；
- 尺寸写死：`deck.slide_width = Inches(13.333)`、`deck.slide_height = Inches(7.5)`，
  即使模板已经是 16:9 也显式设置一次（防止模板被换掉）。

### 3.3 页面预算（可数、可自检）

| 约束 | 值 | 理由 |
|---|---|---|
| 页数 | 默认 8–12；>15 需说明 | 一小时的会讲不完 20 页 |
| 每页标题 | ≤ 20 字 | 标题是论点，不是句子 |
| 每页正文 | ≤ 5 条要点，每条 ≤ 25 字 | 超出就拆页 |
| 每页一个论点 | 正文第一条必须能独立成句 | 防「信息堆砌」 |
| 图表页 | 1 图 + 1 句结论 | 图不解释等于没放 |
| 讲稿 | 每页 30–80 字备注 | PPT 的价值一半在讲稿，见 §3.6 |

自检方式：脚本里统计 `len(slide.shapes.title.text_frame.text)`、正文段落数，
超预算就**打印告警**，让模型在交付说明里写「第 6 页要点 6 条，建议拆页」。

### 3.4 图表：原生图表还是图片，必须二选一而不是混着来

| 场景 | 选择 | 理由 |
|---|---|---|
| 数据后续会被用户改 | **原生图表**（`chart.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, ...)`） | 可编辑、可换数据、跟着主题色走 |
| 视觉设计是重点（信息图、示意图） | **图片**（matplotlib / SVG → PNG） | 原生图表做不到复杂排版 |
| 表格类数据 | 原生表格 | 可编辑 |

**不允许**：把 Excel 截图贴进 PPT。截图在投影上糊、在任何编辑里都是死图。

用 matplotlib 出图需要镜像里装 `matplotlib`——现在**没有**
（`docker/executor-office/Dockerfile:35` 只装了 python-docx / openpyxl / python-pptx）。
这是 [总纲](enterprise-tasks.md) §3.5 里 charts 变体要解决的，P1 前只能用原生图表。

### 3.5 逐页渲染：4 张一组的预算

回灌机制是现成的（`services/agents/runtime/agent_runtime.py:1249`），限制是每轮 4 张。
所以核版面的策略必须是**关键页 + 分批**：

| 页数 | 做法 |
|---|---|
| ≤ 4 页 | 全核 |
| 5–12 页 | 核 4 页：封面、最密的一页、图表页、结尾页 |
| > 12 页 | 核 4 页 + 第二轮再核 4 页（每轮一次 `office.exec` 调用，只渲染这几页） |

渲染成本要算清楚：LibreOffice 转 PDF 是秒级，`EXECUTOR_TIMEOUT_SECONDS` 默认 30 秒
（`config.py:608`）在 12 页 PPT 上很容易超时，必须先按
[office-documents-skill.md](../tools/office-documents-skill.md) 调到 300。

并且——**渲染图必须真的回灌才有意义**。回灌失败的原因不止「没装渲染器」：
模型不支持视觉输入时会记 `workspace.image.skipped(reason=vision_unavailable)`
（`agent_runtime.py:1278`）。所以 `visually_reviewed` 必须由事件判定（同
[document-authoring.md](document-authoring.md) §3.5），否则「我看过了」永远是模型的一句话。

### 3.6 讲稿（notes）是交付物的一部分

`python-pptx` 支持 `slide.notes_slide.notes_text_frame.text = "…"`，写了就在 PowerPoint
的备注区里。这件事经常被忽略，但它决定了 PPT 能不能真的被讲出来：

- 每页备注 30–80 字，写「这一页要说什么、为什么放这张图」；
- 备注里可以写**不适合上屏**的内容（数据口径、可能的提问）；
- 交付说明里写明「已附讲稿」，让用户知道有这东西。

### 3.7 交付内容

1. `pptx` 产物；
2. **首页缩略图**（封面页 PNG 也写进 `/workspace/output/`），让用户在对话里直接看到长什么样——
   `send_file_to_user` 返回 `download_url`，图片类产物可以内联显示；
3. 讲稿说明；
4. 自检结果：页数、超预算页、核过哪几页、有没有核不到。

## 4. 交付契约

```jsonc
{
  "deliverable": "deck",
  "spec": {
    "pages": 10,
    "aspect": "16:9",
    "template": "corp-16x9",
    "audience": "管理层",
    "duration_min": 20
  },
  "checks": {
    "reopened": true,
    "placeholder_only": true,        // 正文全部走占位符，没有绝对坐标正文
    "over_budget_pages": [6],        // 超预算的页号，空数组 = 全部达标
    "rendered_pages": 4,
    "visually_reviewed": true,
    "notes_written": true
  },
  "artifacts": ["artifact_id_pptx", "artifact_id_cover_png"]
}
```

## 5. 分阶段

| 阶段 | 内容 | 验收口径 |
|---|---|---|
| P0-1 | `deck-authoring` 技能：两段式大纲、版式索引表、页面预算、讲稿要求 | 同一需求跑 3 次：页数差 ≤2、每页要点数 ≤5、正文全部在占位符里 |
| P0-2 | 镜内 `corp-16x9` 母版模板 + 版式索引与模板一致（断言） | 打开的 pptx，`slide_width == 13.333in`，每页 `slide.slide_layout.name` 在允许清单内 |
| P0-3 | 关键页渲染 + 分批核对 + 封面缩略图 | 12 页 deck：正好 4 张回灌、`visually_reviewed` 与事件一致、封面 PNG 可在对话里看到 |
| P1 | 图表：原生图表写入 + 图表页版式 | 图表页有 1 个原生 chart + 1 句结论；改数据后图能重算 |
| P2 | matplotlib 图片图表（charts 变体镜像） | 信息图类需求可用；图片进 PPT 后总大小仍 < 5 MB |

## 6. 边界（不做什么）

- **不做设计工具**。不实现拖拽排版、不做对齐吸附、不做主题编辑器。
  用户要精修，下载到 PowerPoint / Keynote 里改。
- **不做 PPT → 视频**。那属于 [visual-and-video.md](visual-and-video.md)，且需要 ffmpeg。
- **不追求「设计感」**。目标是「专业、一致、可编辑」，不是「好看」。
  视觉创意类需求应当明确告知平台不适合，而不是让模型硬做。
- **不用绝对坐标写正文**。唯一例外是装饰元素（分隔线、色块、页码）。
- **不贴截图代替图表**。见 §3.4。
- **不保证一次成型**。页数多、图表多时，明确说「先出前 6 页，确认后再继续」。
- **不内联渲染 pptx 预览**。`doc-preview` 只支持 docx（`services/artifacts/doc_edit.py`）；
  加 pptx 转换器是可选优化，本阶段用页面 PNG 代替。

## 7. 验收

1. **结构合法**：每页都来自模板版式，正文在占位符里；`placeholder_only=true`。
2. **尺寸正确**：16:9 且 `slide_width` / `slide_height` 精确匹配请求。
3. **预算达标**：`over_budget_pages` 为空，或交付说明逐页解释了超限理由。
4. **看得见**：`rendered_pages >= 3` 且有对应 `workspace.image.attached` 事件；
   视觉模型不可用时 `visually_reviewed=false`。
5. **能讲**：每页有备注，`notes_written=true`。
6. **可编辑**：图表是原生 chart（P1 之后），不是图片。

## 8. 测试计划

| 层 | 测什么 |
|---|---|
| 单元 | 版式索引表与模板实际 `slide_layouts` 一致（枚举模板断言）；页面预算统计函数；占位符正文识别（有正文 `add_textbox` 即失败） |
| 技能文本 | 含版式索引表、预算数字、讲稿要求、4 张回灌预算；`/opt/oaos/templates/pptx/` 路径与 Dockerfile `COPY` 一致 |
| 集成 | 生成 10 页 → 重开断言页数/尺寸/版式名；渲染 12 页只回灌 4 张；两轮核对时第二轮仍能看见新渲染的页 |
| 降级 | 无视觉模型 → `workspace.image.skipped` + `visually_reviewed=false`；无 LibreOffice → 交付说明写明「未目视核对」，`rendered_pages=0` |

## 9. 实现状态（P0）

| 交付物 | 位置 | 状态 |
|---|---|---|
| 技能正文 | `backend/app/builtin_skills/deck-authoring/SKILL.md` | ✅ 含版式索引表（0/1/2/5/6）、页面预算、讲稿、4 张核对预算 |
| 母版 | `build_templates.py` 生成 `corp-16x9.pptx`（16:9、主题中文字体、占位符按比例缩放） | ✅ 构建时生成；缩放只处理有自己 `xfrm` 的形状，避免继承值被二次放大 |
| 专家包 | `experts.json` 的 `deck-builder` | ✅ |
| 测试 | `tests/skills/test_office_templates.py`：版式名与索引一致、宽度 > 9.5in（挡「只改 slide_width」）、主题含 CJK 字体与主色 | ✅（本机无 python-pptx 时 skip，CI 装依赖后生效） |

**已补**：`.pptx → Markdown` 只读预览（`doc_edit.PptxDocConverter`，支持标题/要点/表格/图表占位，
不支持 Markdown 回写）；技能包资源白名单放开 `.pptx`（自定义模板可随技能包上传/安装）；
页面预算自检脚本 `inspect_deck.py`（输出 JSON，含 `over_budget_pages`，技能正文已接入）；
原生图表页脚本 `add_chart_slide.py`（按 chart spec 追加原生 PPT 图表；图片图表继续走
`chart-authoring` + `png_id`）；技能包自定义模板挂载：`office.exec` 的 `pptx_template`
参数接受 `skill_name:templates/xxx.pptx`，只允许当前 Agent 已绑定的技能包。

**已补**：图片图表整页脚本 `add_picture_slide.py`（把 `chart-authoring` 产出的 PNG 追加为 PPT 图片页）。

**未做**：无。
