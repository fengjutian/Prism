"""Local productivity tool definitions."""

from .advanced_catalog import FIELDS as COMMON
from .advanced_catalog import _items, _number, _str

TOOLS = {
    "file.snapshot": ("ZIP快照含校验清单", "files", False),
    "file.restore": ("从快照校验并恢复为ZIP副本", "path", False),
    "file.incremental": ("对比快照生成增量备份包", "files baseline", False),
    "file.sync_plan": ("预览相对快照新增变更及缺失项", "files baseline", True),
    "file.tree": ("按指定路径生成目录树", "files", True),
    "file.manifest": ("导出SHA256交付清单", "files", False),
    "file.replace_batch": ("批量替换UTF8文本并打包", "files old new", False),
    "file.find_large": ("按大小阈值筛选文件", "files threshold", True),
    "file.find_empty": ("筛选空文件", "files", True),
    "file.sequence": ("批量编号打包", "files prefix", False),
    "file.flatten": ("扁平化目录并打包", "files", False),
    "file.concat_text": ("拼接UTF8文本带来源标题", "files", False),
    "pdf.bookmarks": ("读取PDF书签", "path", True),
    "pdf.set_bookmarks": ("按页标题重建PDF书签", "path labels", False),
    "pdf.annotations": ("列出PDF批注", "path", True),
    "pdf.annotate": ("添加文字批注", "path page x y text", False),
    "pdf.fields": ("读取PDF表单字段", "path", True),
    "pdf.fill": ("填写PDF文本表单", "path replacements", False),
    "pdf.redact": ("精确匹配并移除PDF可搜索文字", "path old", False),
    "pdf.highlight": ("高亮匹配的PDF文字", "path old", False),
    "pdf.split": ("按页拆分为ZIP", "path", False),
    "pdf.searchable": ("单页扫描件重建可搜索PDF", "path page", False),
    "word.toc": ("生成Word目录域", "path", False),
    "word.style": ("设置正文默认字体字号", "path family points", False),
    "word.page_break": ("追加分页及段落", "path text", False),
    "word.comment": ("给匹配段落添加批注", "path old text", False),
    "word.comments": ("读取Word批注", "path", True),
    "word.mail_merge": ("按记录批量套打Word文档", "path records", False),
    "word.margins": ("设置页边距毫米", "path margin", False),
    "word.landscape": ("横向页面布局", "path", False),
    "word.page_numbers": ("页脚追加页码域", "path", False),
    "word.links": ("提取正文超链接", "path", True),
    "word.table_csv": ("导出指定表格CSV", "path index", False),
    "word.statistics": ("统计字数段落和表格", "path", True),
    "excel.pivot": ("生成交叉汇总表数值求和", "path sheet column series metric", False),
    "excel.groupby": ("按列分组求和", "path sheet column series", False),
    "excel.join": ("按同名列左连接两个工作表", "path sheet other column", False),
    "excel.lookup": ("精确查找并返回匹配行", "path sheet column old", True),
    "excel.deduplicate": ("按列去重保留首行", "path sheet column", False),
    "excel.conditional_format": ("高亮大于阈值的数值", "path sheet column cutoff", False),
    "excel.split": ("按列分组拆分工作簿ZIP", "path sheet column", False),
    "excel.compare": ("对比两份工作簿同名表", "paths sheet", True),
    "excel.clean": ("清理单元格首尾空白和空行", "path sheet", False),
    "excel.dashboard": ("汇总统计与柱状图", "path sheet column series", False),
    "excel.protect": ("启用工作表防误编辑保护", "path sheet", False),
    "excel.transpose": ("转置工作表", "path sheet", False),
    "excel.profile": ("统计列空值与数值范围", "path sheet", True),
    "excel.sort": ("按指定列升序排列", "path sheet column", False),
    "excel.hide": ("隐藏指定列", "path sheet column", False),
    "excel.print": ("设置横向单页宽打印", "path sheet", False),
    "ppt.masters": ("列出母版和布局", "path", True),
    "ppt.palette": ("统一标题和正文配色", "path color", False),
    "ppt.align": ("整页形状左对齐", "path page", False),
    "ppt.chart": ("追加柱状图幻灯片", "path title labels amounts", False),
    "ppt.merge": ("合并多份演示的文本内容为新幻灯片", "paths", False),
    "ppt.duplicate": ("复制指定页文字和位置", "path page", False),
    "ppt.delete": ("删除指定幻灯片", "path page", False),
    "ppt.reorder": ("按完整页序重排幻灯片", "path pages", False),
    "ppt.background": ("设置页面背景色", "path page color", False),
    "ppt.numbers": ("追加幻灯片页码", "path", False),
    "ppt.textbox": ("添加指定位置文本框毫米", "path page x y width height text", False),
    "ppt.notes_export": ("导出全部备注为文本", "path", False),
    "visio.create": ("生成基础可编辑VSDX流程图", "steps", False),
    "visio.read": ("读取VSDX首页形状", "path", True),
    "visio.add_shape": ("向基础VSDX追加矩形", "path title", False),
    "visio.connect": ("在基础VSDX中添加连线", "path source target", False),
    "visio.layout": ("基础VSDX按网格重排", "path", False),
    "visio.export": ("基础VSDX导出SVG", "path", False),
    "diagram.uml": ("生成类图SVG", "nodes edges", False),
    "diagram.er": ("生成实体关系图SVG", "nodes edges", False),
    "diagram.swimlane": ("生成泳道图SVG", "nodes edges", False),
    "diagram.organization": ("生成组织架构图SVG", "nodes edges", False),
    "diagram.gantt": ("生成甘特图SVG", "tasks", False),
    "diagram.network": ("生成网络拓扑SVG", "nodes edges", False),
    "diagram.architecture": ("生成架构分层SVG", "nodes edges", False),
    "diagram.mermaid": ("导出Mermaid流程图源码", "nodes edges", False),
    "convert.markdown_html": ("基础Markdown转HTML", "path", False),
    "convert.html_text": ("HTML提取纯文本", "path", False),
    "convert.html_word": ("HTML正文转Word", "path", False),
    "convert.word_html": ("Word正文与表格转HTML", "path", False),
    "convert.text_epub": ("UTF8文本转EPUB", "path title", False),
    "convert.epub_text": ("按阅读顺序从EPUB提取文本", "path", False),
    "convert.text_odt": ("UTF8文本转ODT", "path", False),
    "convert.odt_text": ("ODT段落转纯文本", "path", False),
    "convert.text_rtf": ("UTF8文本转RTF", "path", False),
    "convert.excel_html": ("工作表转HTML表格", "path sheet", False),
    "convert.csv_excel": ("UTF8CSV转Excel", "path", False),
    "convert.ppt_html": ("PPT文本转HTML", "path", False),
    "ocr.layout": ("OCR文字块及坐标", "path", True),
    "ocr.invoice": ("票据号码日期金额候选", "path", True),
    "ocr.contact": ("名片邮箱电话候选", "path", True),
    "ocr.table": ("OCR按行重建表格Excel", "path", False),
    "ocr.batch": ("批量图片识别导出文本", "paths", False),
    "ocr.json": ("导出文字位置及置信度JSON", "path", False),
    "ocr.low_confidence": ("筛选低置信度识别块", "path confidence", True),
    "ocr.search": ("查找文字并返回位置", "path old", True),
    "ocr.overlay": ("绘制OCR区域预览", "path", False),
    "ocr.markdown": ("按行导出识别文本Markdown", "path", False),
    "image.remove_background": ("按颜色容差去除纯色背景", "path color tolerance", False),
    "image.trim": ("自动裁掉同色边缘", "path", False),
    "image.pad": ("居中扩展画布", "path width height color", False),
    "image.exif": ("查看基础EXIF信息", "path", True),
    "image.strip": ("去除元数据导出PNG", "path", False),
    "image.batch_resize": ("批量等比缩放输出ZIP", "paths width height", False),
    "image.grayscale": ("转灰度图", "path", False),
    "image.blur": ("高斯模糊", "path radius", False),
    "image.sharpen": ("锐化图片", "path", False),
    "image.pixelate": ("指定区域像素化", "path x y width height", False),
    "image.palette": ("提取主色板", "path", True),
    "image.difference": ("生成两图差异图", "paths", False),
    "image.icon": ("输出多尺寸ICO", "path", False),
    "image.print_sheet": ("A4多图打印排版PDF", "paths column", False),
}


def _int(lo=1, hi=100):
    return _number(lo, hi, "integer")


FIELDS = {
    "baseline": _str(512),
    "threshold": _int(0, 16777216),
    "prefix": _str(64),
    "labels": _items(_str(100), 1, 100),
    "family": _str(64),
    "points": _int(6, 96),
    "records": _items(COMMON["replacements"], 1, 20),
    "margin": _int(1, 60),
    "index": _int(),
    "metric": _int(1, 1024),
    "other": _str(31),
    "cutoff": _number(-1e15, 1e15),
    "color": {"type": "string", "pattern": "^#[a-fA-F0-9]{6}$"},
    "amounts": _items(_number(-1e12, 1e12), 1, 100),
    "source": _int(),
    "target": _int(),
    "nodes": _items(_str(40), 1, 24),
    "edges": _items(_items(_int(1, 24), 2, 2), 0, 48),
    "tasks": _items(
        {
            "type": "object",
            "properties": {"label": _str(60), "start": _int(0, 365), "duration": _int(1, 365)},
            "required": ["label", "start", "duration"],
            "additionalProperties": False,
        }
    ),
    "confidence": _number(0, 1),
    "tolerance": _int(0, 255),
    "radius": _int(1, 30),
}


def constrain(name, props):
    if name == "file.snapshot":
        props["files"] = {**props["files"], "maxItems": 199}
    if name == "file.sequence":
        props["prefix"] = {**props["prefix"], "pattern": r"^[^/\\]+$"}
    if name == "excel.pivot":
        for field, desc in (("column", "行分类列号"), ("metric", "列分类列号"), ("series", "求和数值列号")):
            props[field] = {**props[field], "description": desc}
    if name == "pdf.redact":
        props["old"] = {
            **props["old"],
            "description": "仅移除匹配的可搜索文字。请另行检查图片、隐藏信息和元数据。",
        }
    if name in ("excel.compare", "image.difference"):
        props["paths"] = _items(_str(512), 2, 2)
    elif "paths" in props:
        props["paths"] = _items(_str(512), 2, 8)
    if name == "image.print_sheet":
        props["column"] = _int(1, 4)
    if name.startswith("ocr.") or name == "pdf.searchable":
        props["path" if "path" in props else "paths"] = {
            **props.get("path", props.get("paths")),
            "description": "PDF" if name == "pdf.searchable" else "PNG/JPEG/WebP",
        }
