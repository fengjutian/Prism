---
name: deck-authoring
description: Create and redesign editable PowerPoint decks with themes, illustrations, diagrams, speaker notes and rendered slide checks. 制作、美化、逐页检查和修复 PPT。
---

# 演示文稿（PPT）制作

这份技能补充**版式与表达层**。容器约定、`office.exec` 用法、产物交付见 `office-documents` 技能。

## 一、先定大纲，再填页面

```text
1. 先读材料，提取受众、目标、时长、页数和模板。只集中询问会改变结论或阻碍制作的缺失信息。
2. 新建时先规划每页的结论、证据和画面。用户只要大纲或要求先审稿时，展示逐页计划并停在约定阶段。
3. 用户要成品且材料足够时直接制作。修改已有文件时先检查原稿，只改指定范围，另存副本。
4. 重开文件 → 检查内容 → 有条件时渲染关键页 → 修正并复查 → 交付
```

页数优先遵循用户要求。没有指定时按内容和时长安排，常规汇报参考 8–12 页。
**大纲里每页只能有一个论点**——两个论点就是两页。

## 风格模板、配图与一键改稿

在 office.exec 中先检查 `{{DECK_DESIGN_SCRIPT}}` 是否存在。新建无指定母版的演示文稿时，使用下面的模板引擎。用户提供母版、需要原生数据图表或有特殊页面时，用后文母版流程制作，再用引擎检查输出。旧镜像没有脚本时沿用后文制作和渲染流程，说明未运行自动修复。

可选主题有 business 商务青绿、tech 深色科技、minimal 极简、academic 暖色学术、pitch 紫色路演、training 蓝色培训。根据用途选一种贯穿全稿。将 UTF-8 计划写入 /workspace/plan.json，再运行：

```sh
python3 {{DECK_DESIGN_SCRIPT}} /workspace/plan.json /workspace/output/deck.pptx --theme tech --preview /workspace/review
```

```json
{"slides":[
  {"kind":"cover","title":"试点上线计划","subtitle":"实施评审","notes":"开场说明本轮试点的边界和本次会议需要确定的事项。"},
  {"kind":"flow","title":"先小范围验证再推广","items":["需求确认","试点验证","分批推广"],"notes":"逐步解释验收条件，并说明出现异常时如何暂停推广。"}
]}
```

每页都写 title 和 notes。除 cover 外提供 1–5 个简短字符串 items。content 为编号要点，flow 为可编辑箭头流程，timeline 为时间轴（每项带日期），compare 为并列对比，image 为左文右图。专业关系图还可使用 chart-authoring。不要把流程或数据交给生图模型绘制。

需要场景配图且工具可用时，调用 media.generate_image，prompt 写明主体、构图、风格和无文字要求，size 选 1536x1024。不要把保密原文传给外部图片服务。将返回的 artifact_id 作为 office.exec 的 png_id，image 页添加 "image":"/workspace/input/chart.png"。每次只挂一张图，不同图片分次处理并传递新版 pptx_id。服务不可用时用原生图形表达内容并说明。不要虚构已生成的插图。

美化旧稿时用 pptx_id 挂载原件，传入原稿路径替换 JSON。用户要求保留品牌或仅修复时省略 --theme，局部修改加 --pages 2 4（从 1 起）。每次都使用新的输出文件和预览目录：

```sh
python3 {{DECK_DESIGN_SCRIPT}} /workspace/input/deck.pptx /workspace/output/revised.pptx --theme business --preview /workspace/review
```

--preview 将全部页面渲染到 page-001.png 等文件，检查文本区域、空白和低对比度，必要时尝试适配并复查。按页查看 JSON 的 fixes、issues 和 visual。对仍有 check_text、low_contrast 或复杂背景的页优先看图，必要时调整文案、分栏或拆页，再次渲染。机器检查不等于目视检查。只复制封面和需目视的预览到输出目录。若渲染不可用，省略 --preview 并如实报告。

## 二、使用企业母版时优先使用占位符

母版在镜像里，路径固定：

```text
{{PPTX_TEMPLATE_CORP_16X9_PATH}}     16:9、中文字体、企业配色、页脚
```

以下索引仅适用于内置母版。用户提供母版或原稿时，保留其尺寸和主题，先检查实际版式和占位符，再按用途选择。不要对原稿执行下方的尺寸重设。

| 索引 | 版式名 | 用途 | 用法 |
| --- | --- | --- | --- |
| 0 | Title Slide | 封面 | `slide.shapes.title` + `placeholders[1]` 副标题 |
| 1 | Title and Content | 要点页 | 标题 + 正文占位符（多级） |
| 2 | Section Header | 章节页 | 分隔大段 |
| 5 | Title Only | 图表/图片页 | 标题 + 自己加图表 |
| 6 | Blank | 特殊版式 | 仅装饰 |

```python
from pptx import Presentation
from pptx.util import Inches

deck = Presentation("{{PPTX_TEMPLATE_CORP_16X9_PATH}}")
# 母版已是 16:9；仍然显式设一次，防止母版被换掉
deck.slide_width = Inches(13.333)
deck.slide_height = Inches(7.5)

slide = deck.slides.add_slide(deck.slide_layouts[1])
slide.shapes.title.text = "三条结论支撑这个判断"        # 标题 ≤ 20 字
body = slide.placeholders[1].text_frame                 # 正文走占位符
body.text = "第一条要点"
p = body.add_paragraph(); p.text = "第二条要点"; p.level = 0
deck.save("/workspace/output/deck.pptx")
```

**禁止**用 `add_textbox` 摆正文。绝对坐标在投影上或许像，但在 PowerPoint 里
「重设版式」会全部散架，用户改一个字就把框撑破。只有分隔线、色块、图注、页码这类
装饰元素可以用 `add_textbox`。

## 三、页面预算（可数，写完自己数一遍）

| 约束 | 值 |
| --- | --- |
| 每页标题 | ≤ 20 字，是论点不是句子 |
| 每页要点 | ≤ 5 条，每条 ≤ 25 字 |
| 每页表格 | ≤ 6 列、≤ 8 行（超了放附录） |
| 图表页 | 1 张图 + 1 句结论 |
| 讲稿 | 每页 30–80 字备注 |

生成后统计一遍，超了要么拆页，要么在交付说明里写"第 6 页要点 6 条，建议拆页"：

```python
for i, slide in enumerate(deck.slides, 1):
    title = slide.shapes.title.text if slide.shapes.title else ""
    if len(title) > 20:
        print(f"page {i}: title too long ({len(title)})")
```

生成后优先运行平台自检脚本。根据 `over_budget_pages` 和逐页 `problems` 检查标题、要点及表格。
按 `missing_notes_pages` 补齐应有的讲稿，用 `notes_chars` 复核篇幅。旧版脚本缺字段时用 python-pptx 读取备注和表格行列数。
默认页数提示 `within_page_budget` 仅供参考。局部编辑只修订授权范围内的问题。

```sh
python3 {{DECK_INSPECTION_SCRIPT}} /workspace/output/deck.pptx
```

## 四、图表：原生优先，截图禁止

| 情况 | 做法 |
| --- | --- |
| 数据后续可能被改 | **原生图表**：`chart_data = CategoryChartData()` → `slide.shapes.add_chart(...)` |
| 视觉设计是重点（信息图、复杂对比） | 先用 `chart-authoring` 技能渲染 PNG，再用 `png_id` 挂进容器 `add_picture` |
| 表格数据 | 原生表格 `shapes.add_table(...)` |

- **绝不**贴 Excel 截图：投影糊，且在任何编辑里都是死图。
- 渲染图表前先跑 `python3 {{CHART_RENDER_SCRIPT}} --check`；不可用就退回原生图表，
  不要手写 matplotlib。
- 原生图表会跟着母版主题色走，不要逐系列手调颜色。
- 图表页必须有结论句（放在标题或图下第一行），图不解释等于没放。
- 不想手写 python-pptx 图表代码时，用镜像脚本按同一份 chart spec 追加原生图表页：

```sh
python3 {{ADD_CHART_SLIDE_SCRIPT}} /workspace/output/deck.pptx /workspace/chart-spec.json /workspace/output/deck.pptx --title "营收趋势"
```

## 五、讲稿：每页都要有

PPT 的价值一半在讲稿。每页写 30–80 字，讲"这页要说什么、为什么放这张图"，
不适合上屏的口径与预设提问也放这里：

```python
slide.notes_slide.notes_text_frame.text = "这一页回答'为什么现在做'：先给增速，再给竞品动作。"
```

## 六、核对：一次最多看 4 页

- 渲染：`python3 {{OFFICE_RENDER_SCRIPT}} /workspace/output/deck.pptx /workspace/output/deck-pages`
- 平台一次工具调用**最多回灌 4 张图**。所以按页数选关键页：

| 页数 | 看哪几页 |
| --- | --- |
| ≤ 4 | 全部 |
| 5–12 | 封面、最密的一页、图表页、结尾页 |
| > 12 | 先看 4 页，改完再渲染另一批 4 页 |

- **收到图才算看过**。没收到图就写"文件已重开校验，版面未做目视核对"。
- 渲染目录必须每次新建（已存在会失败）。

## 七、交付

- 交付已校验的 `pptx`。渲染成功时附封面 PNG，渲染不可用时明确说明，仍交付通过文件校验的成品。
- 用 `send_file_to_user` 交付，回复里给下载链接 + 一句话说明（页数、讲稿是否附上、
  核过哪几页）。
- 回复里不要贴整份大纲正文，摘要即可。

## 边界（不要做）

- 不做设计工具：不对齐吸附、不做主题编辑器、不做动画与切换效果。
- 不做 PPT → 视频（那是另一条能力线）。
- 不用绝对坐标写正文；不用截图代替图表；不把整段文档搬到一页上。
- 不为了"页数够"拆废话页。宁可 8 页讲清楚，不要 20 页念稿。
- 不编造数据。没有数据就画"待补充"占位并说明。
- 不交付没重新打开校验过的文件。
