---
name: deck-authoring
description: Build a 16:9 PowerPoint deck from a corporate master — outline first, one point per slide, placeholder-only text, page budgets, native charts, speaker notes, and honest per-page visual checks. 用母版做 16:9 演示文稿。
---

# 演示文稿（PPT）制作

这份技能补充**版式与表达层**。容器约定、`office.exec` 用法、产物交付见 `office-documents` 技能。

## 一、先定大纲，再填页面

```text
1. 问清三件事（一句话问完）：给谁看、讲多久、几页
2. 输出大纲：每页一行「标题 + 这一页要说的那句话」
3. 用户确认页数后一次性生成（PPT 文字量小，通常一次调用装得下）
4. 渲染关键页 → 看图 → 修正 → 交付
```

页数默认 8–12。超过 15 页要说明为什么（否则一定是内容没收敛）。
**大纲里每页只能有一个论点**——两个论点就是两页。

## 二、母版：只用占位符，不用绝对坐标

母版在镜像里，路径固定：

```text
/opt/oaos/templates/pptx/corp-16x9.pptx     16:9、中文字体、企业配色、页脚
```

版式索引（**只允许这四个**，其余索引在不同母版里不一致）：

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

deck = Presentation("/opt/oaos/templates/pptx/corp-16x9.pptx")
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

也可以直接跑平台自检脚本，输出 JSON（含 `over_budget_pages`）：

```sh
python3 /opt/oaos/office-templates/inspect_deck.py /workspace/output/deck.pptx
```

## 四、图表：原生优先，截图禁止

| 情况 | 做法 |
| --- | --- |
| 数据后续可能被改 | **原生图表**：`chart_data = CategoryChartData()` → `slide.shapes.add_chart(...)` |
| 视觉设计是重点（信息图、复杂对比） | 先用 `chart-authoring` 技能渲染 PNG，再用 `png_id` 挂进容器 `add_picture` |
| 表格数据 | 原生表格 `shapes.add_table(...)` |

- **绝不**贴 Excel 截图：投影糊，且在任何编辑里都是死图。
- 渲染图表前先跑 `python3 /opt/oaos/charts/render_chart.py --check`；不可用就退回原生图表，
  不要手写 matplotlib。
- 原生图表会跟着母版主题色走，不要逐系列手调颜色。
- 图表页必须有结论句（放在标题或图下第一行），图不解释等于没放。
- 不想手写 python-pptx 图表代码时，用镜像脚本按同一份 chart spec 追加原生图表页：

```sh
python3 /opt/oaos/charts/add_chart_slide.py /workspace/output/deck.pptx /workspace/chart-spec.json /workspace/output/deck.pptx --title "营收趋势"
```

## 五、讲稿：每页都要有

PPT 的价值一半在讲稿。每页写 30–80 字，讲"这页要说什么、为什么放这张图"，
不适合上屏的口径与预设提问也放这里：

```python
slide.notes_slide.notes_text_frame.text = "这一页回答'为什么现在做'：先给增速，再给竞品动作。"
```

## 六、核对：一次最多看 4 页

- 渲染：`python3 /opt/oaos/office-documents/render.py /workspace/output/deck.pptx /workspace/output/deck-pages`
- 平台一次工具调用**最多回灌 4 张图**。所以按页数选关键页：

| 页数 | 看哪几页 |
| --- | --- |
| ≤ 4 | 全部 |
| 5–12 | 封面、最密的一页、图表页、结尾页 |
| > 12 | 先看 4 页，改完再渲染另一批 4 页 |

- **收到图才算看过**。没收到图就写"文件已重开校验，版面未做目视核对"。
- 渲染目录必须每次新建（已存在会失败）。

## 七、交付

- 交付 `pptx` 产物；**另外把封面页 PNG 也写进 `/workspace/output/`** 并交付，
  用户不用下载就能看到成品长什么样。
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
