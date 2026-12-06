---
name: office-documents
description: Create, edit, inspect and render Word documents, Excel workbooks and PowerPoint presentations in the executor sandbox. 创建、检查、修改和渲染 Word、Excel、PowerPoint 文件。
---

# Office documents

在隔离执行器里创建、检查、修改和渲染 Word / Excel / PowerPoint 文件。

所有命令都通过 `office.exec` 工具执行。容器内的约定：

- 工作目录是 `/workspace`，**只有 `/workspace` 和 `/tmp` 可写**（根文件系统是只读的）；
- 成品必须写进 `/workspace/output/`——只有那里会被收集成产物并交付给用户；
- **每次调用都是一个全新容器**，`/workspace` 不跨调用保留。

## 先看环境有没有依赖

动手前先确认执行环境具备什么：

```sh
python3 -c "import docx, openpyxl, pptx" && echo office-python-ok
python3 /opt/oaos/office-documents/render.py --check
```

- **编辑**需要执行器环境里有 `python-docx`、`openpyxl`、`python-pptx`。导入失败就明确告诉用户缺哪个包，
  并且**不要**交付一个自己都打不开的文件。
- **页面预览**还需要 LibreOffice（`soffice`）和 Poppler（`pdftoppm`）。`--check` 会打印缺了什么。
- 预览不可用时，仍然要按下面的方式重新打开并校验文件，但**必须说明版面没有做过目视检查**。
  绝不能声称自己做了逐页检查而其实没有。

## 一次调用做完一件事

一次调用里要把「生成 + 校验 + 预览」做完；容器不保留上一次的文件。
需要接着上一轮的成品继续改时，用输入挂载把那个产物的 id 传进来（见文末表格）。

写脚本用 heredoc 落到 `/workspace` 再执行，别指望 `python3 -c` 装得下一份完整脚本：

```sh
cat > /workspace/build.py <<'PY'
from pptx import Presentation
from pptx.util import Inches

deck = Presentation()
slide = deck.slides.add_slide(deck.slide_layouts[0])
slide.shapes.title.text = "季度回顾"
deck.save("/workspace/output/deck.pptx")
PY
python3 /workspace/build.py
```

| 格式 | 创建 | 读取并修改 | 交付前检查 |
| --- | --- | --- | --- |
| Word | `from docx import Document`；`doc = Document()` | `Document(input_path)`；改段落 / run / 表格单元格后 `doc.save(output_path)`；只改单个 run 能保住原有格式 | 用 `Document(output_path)` 重新打开，检查标题、表格和要求的文字 |
| Excel | `from openpyxl import Workbook`；`book = Workbook()` | `openpyxl.load_workbook(input_path, data_only=False)`；改目标工作表或单元格，保留公式后存到输出路径 | 重新打开，检查工作表名、目标单元格的值和公式；计算结果属于交付内容时用表格软件重算 |
| PowerPoint | `from pptx import Presentation`；`deck = Presentation()` | `Presentation(input_path)`；改形状 / run / 图表后 `deck.save(output_path)` | 重新打开输出文件，检查页数、标题和目标形状的内容 |

## 产物与交付

- 成品写进 `/workspace/output/`，用有含义的文件名；编辑已有文件时保留原件，另存新文件。
- 执行器会把 `/workspace/output/` 下的文件收集成产物（工具结果里的 `artifacts` 字段，带 `artifact_id`），
  用户可以直接下载。**不要**把文件内容读进上下文再贴给用户——那是把二进制塞进最贵的通道。
- 页面预览的 PNG 也写进 `/workspace/output/`，用户能看到页面长什么样。

## 页面预览

只有 `--check` 报告渲染器可用时才做预览。每次用一个新的预览目录（已存在会直接失败）：

```sh
python3 /opt/oaos/office-documents/render.py /workspace/output/report.docx /workspace/output/report-pages
```

预览目录里会有 `document.pdf` 和 `page-*.png`。打开这些图检查表格、换行和溢出，再把成品交给用户。
命令失败就报告缺哪个渲染器，并说清楚「文件校验」和「目视检查」是两件事。

## 输入挂载（改既有文件）

要基于既有文件继续改，把产物 id 放进对应参数。挂载是**只读**的：先复制到 `/workspace/output/` 再改，
不要直接改挂载进来的文件。

| 参数 | 容器内路径 |
| --- | --- |
| `docx_id` | `/workspace/input/document.docx` |
| `xlsx_id` | `/workspace/input/workbook.xlsx` |
| `pptx_id` | `/workspace/input/deck.pptx` |
| `png_id` | `/workspace/input/chart.png` |

要画**数据图表**，别在这里手写 matplotlib：用 `chart-authoring` 技能的规格脚本
（`/opt/oaos/charts/render_chart.py`），渲染出的 PNG 产物再通过 `png_id` 挂进文档或幻灯片。

用户直接上传的附件会被解析成文本注入上下文，**不是**可编辑的原始文件：要把上传件变成成品，
按解析出来的内容重新生成，而不是指望在容器里改那个附件。
