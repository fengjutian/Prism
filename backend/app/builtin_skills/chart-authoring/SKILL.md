---
name: chart-authoring
description: Render data charts from a JSON spec inside the Office executor — pick the right chart type, keep the numbers honest, produce 200-dpi PNG/SVG, then embed it into a deck or document. 用规格渲染数据图表。
---

# 数据图表

这份技能管**数据图**（柱/线/面积/堆叠/饼/散点）与 **DOT 示意图**（架构图/流程图/关系图）。
插画不在这里。渲染器由执行器镜像提供，`office.exec` 调用它——不需要额外工具：

```sh
python3 /opt/oaos/charts/render_chart.py --check        # 先确认图表环境
python3 /opt/oaos/charts/render_diagram.py --check      # 示意图需要 Graphviz
```

示意图用 DOT 文本交给 Graphviz 渲染：

```sh
python3 /opt/oaos/charts/render_diagram.py /workspace/diagram.dot /workspace/output/diagram.png
```

插入到 PPT 时，数据可能被修改的图用**原生图表**，不想手写 python-pptx 代码时用：

```sh
python3 /opt/oaos/charts/add_chart_slide.py deck.pptx chart-spec.json out.pptx --title "营收趋势"
```

图片图表（已渲染的 PNG）追加整页：

```sh
python3 /opt/oaos/charts/add_picture_slide.py deck.pptx /workspace/input/chart.png out.pptx --title "营收趋势" --caption "结论一句话"
```

`--check` 打印 `charts available` 才能画；打印 `charts unavailable` 就明确告诉用户
"镜像没开图表能力（构建时需要 `--build-arg CHARTS=on`）"，**不要**自己手写 matplotlib 顶替。

## 一、先选图型，再写规格

| 要说的事 | 图型 | 不要用 |
| --- | --- | --- |
| 比大小 | `bar`（横向优先） | 饼图、3D |
| 看趋势 | `line` | 柱状（时间点少且非等距时才勉强） |
| 看累计结构 | `area` / `stacked_bar` | 多条折线叠在一起 |
| 看占比 | `pie`（≤4 类） | 8 类的饼图 |
| 看相关性 | `scatter` | 双轴折线 |

一页/一段只放**一个结论**。图型选错比配色难看严重得多。

## 二、规格是数据，不是代码

把规格写进 `/workspace/chart-spec.json`，再渲染：

```sh
cat > /workspace/chart-spec.json <<'JSON'
{
  "kind": "bar",
  "columns": ["月份", "营收", "成本"],
  "rows": [["1月", 120, 80], ["2月", 150, 96], ["3月", 132, 88]],
  "title": "Q1 营收与成本",
  "subtitle": "单位：万元",
  "theme": "corp",
  "size": {"width_in": 8, "height_in": 4.5},
  "output": {"dpi": 200}
}
JSON
python3 /opt/oaos/charts/render_chart.py /workspace/chart-spec.json /workspace/output/chart.png
```

字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `kind` | ✅ | `bar` / `line` / `area` / `stacked_bar` / `pie` / `scatter` |
| `columns` | ✅ | 表头，第一列是类别/时间轴，其余是数值列 |
| `rows` | ✅ | 二维数组，每行长度必须等于表头长度；≤ 500 行 |
| `series` | | 要画的列名，默认第一列以外的全部；≤ 8 条；`pie` 只能一条 |
| `x` | | 类别列名，默认 `columns[0]` |
| `title` / `subtitle` | | 标题 / 单位与口径（**单位写这里**，别只写在正文） |
| `theme` | | `corp`（默认，深蓝主色）/ `neutral` |
| `size` | | `width_in` / `height_in`，2–16 英寸 |
| `labels` | | 是否标数值，默认关（点太密别开） |
| `output` | | `dpi`（72–600，默认 200）、`transparent` |

规格不合法时脚本退出码 2 并打印原因（列数不一致、非数字、未知列、饼图多系列、行数超限）。
**照着报错改规格，不要绕过校验**。

## 三、数字纪律

- 数据来自产物（xlsx / csv）时，先用 `openpyxl` 读出来生成规格，**不要手打数字**；
  图上数值必须与表格逐格一致。
- 用户没给数据就**问**，不要编。宁可交一张"待补数据"的说明，也不要交一张假图。
- 坐标轴不从非零起点截断（除非用户在标题里要求并写明），否则是在误导读者。
- `rows` 超过 500 行先聚合（按周/按月/按类），原始明细不是图该干的事。

## 四、把图放进文档或幻灯片

图表渲染完是**产物**（`artifact_id`）。要嵌进 docx / pptx：

```text
① 渲染 → 产物 P（PNG）
② office.exec(png_id=P, command="...")   # 只读挂载到 /workspace/input/chart.png
③ 在脚本里 add_picture("/workspace/input/chart.png", width=Inches(6))
```

- 文档里：宽度不超过正文宽度（A4 约 6 英寸），图下加一句图注"图 1 Q1 营收"。
- 幻灯片里：整页图用 `Title Only` 版式，标题就是结论；图宽 ≤ 11 英寸。
- 不要用截图工具二次裁切——直接用渲染出来的原图。

## 五、交付前看一眼

- 渲染成功只说明文件存在，**不说明好看**。渲染出的 PNG 会被平台回灌给你（一次最多 4 张），
  收到图之后检查：中文没变方块、图例没压住线、数值标签没重叠。
- 没收到图就写"图已生成，未做目视核对"。
- 交付时说明：图型、数据来源（哪个产物/哪张表）、单位、有没有核过。

## 边界（不要做）

- 示意图只走 Graphviz DOT；镜像没装 Graphviz（`--check` 失败）时如实说明，不用手写 SVG 摆坐标顶替。
- 不做设计图、插画、信息图——那是生成式模型的能力，走外部 provider。
- 不用 3D 图、渐变填充、装饰性网格线。
- 不为了让图"好看"改数据、截断轴、隐藏不利区间。
