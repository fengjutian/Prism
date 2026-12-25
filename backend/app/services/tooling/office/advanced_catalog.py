"""Closed operation list and additional input constraints for local tools."""

from __future__ import annotations

from typing import Any

TOOLS = {
    "file.inventory": ("文件清单、大小及类型统计", "files", True),
    "file.rename_batch": ("按字面替换文件名并打包副本", "files old new", False),
    "file.classify": ("按扩展名分类打包副本", "files", False),
    "file.split": ("按固定字节分卷打包", "path chunk_bytes", False),
    "file.merge": ("按输入顺序合并二进制分卷", "files", False),
    "file.transcode": ("文本编码转换", "path source_encoding target_encoding", False),
    "file.text_diff": ("比较两份 UTF-8 文本的逐行差异", "paths", True),
    "pdf.render": ("PDF 页面渲染为 PNG", "path page", False),
    "pdf.ocr": ("扫描 PDF 单页 OCR 识别", "path page", True),
    "pdf.tables": ("提取 PDF 单页表格", "path page", True),
    "pdf.watermark": ("加盖单页 PDF 水印到各页", "path overlay", False),
    "pdf.number": ("添加 PDF 页码", "path", False),
    "pdf.compress": ("清理冗余对象并重新压缩 PDF", "path", False),
    "pdf.delete_pages": ("删除指定 PDF 页并导出副本", "path pages", False),
    "word.template": ("批量填充 Word 正文和表格模板", "path replacements", False),
    "word.headings": ("读取 Word 标题大纲", "path", True),
    "word.header_footer": ("设置 Word 页眉页脚", "path header footer", False),
    "word.picture": ("向 Word 末尾插入图片", "path picture", False),
    "word.compare": ("比较两份 Word 正文内容", "paths", True),
    "excel.freeze": ("冻结表格行列", "path sheet row column", False),
    "excel.filter": ("为工作表设置自动筛选区域", "path sheet", False),
    "excel.style": ("设置表头样式与自适应列宽", "path sheet", False),
    "excel.chart": ("用指定两列创建柱状图或折线图", "path sheet column series chart_type title", False),
    "excel.validation": ("为指定列设置下拉选项", "path sheet column choices", False),
    "excel.formulas": ("列出工作表中的公式及位置", "path sheet", True),
    "excel.stack": ("合并相同表头的多个工作表", "path sheet", False),
    "ppt.set_notes": ("设置幻灯片演讲备注", "path page text", False),
    "ppt.picture": ("向幻灯片指定位置插入图片", "path page picture x y width", False),
    "ppt.table": ("追加表格幻灯片", "path rows title", False),
    "ppt.template": ("批量填充幻灯片占位文本", "path replacements", False),
    "ppt.outline": ("提取全部幻灯片标题", "path", True),
    "convert.office_pdf": ("Word Excel PPT 转 PDF", "path", False),
    "convert.word_markdown": ("Word 正文标题和段落转 Markdown", "path", False),
    "convert.markdown_word": ("Markdown 标题段落列表转 Word", "path", False),
    "convert.ppt_markdown": ("PPT 逐页导出 Markdown", "path", False),
    "convert.pdf_text": ("PDF 全文导出 UTF-8 文本", "path", False),
    "image.watermark": ("叠加右下角图片水印", "path picture opacity", False),
    "image.contact_sheet": ("多图网格缩略图", "paths column width", False),
    "image.compress": ("压缩为指定质量 JPEG", "path quality", False),
    "image.enhance": ("调整亮度与对比度", "path brightness contrast", False),
    "image.flip": ("水平或垂直镜像", "path axis", False),
    "image.ocr": ("图片文字 OCR 识别", "path", True),
    "video.concat": ("拼接多个 MP4 画面并统一尺寸，输出无声视频", "paths", False),
    "video.speed": ("调整 MP4 播放速度并同步音轨", "path speed", False),
    "video.transcode": ("转码 H.264 MP4", "path", False),
    "video.audio": ("提取视频原有音轨为 WAV", "path", False),
    "video.crop": ("裁剪视频画面", "path x y width height", False),
    "video.rotate": ("旋转视频画面", "path angle", False),
    "audio.info": ("读取音频采样率声道与时长", "path", True),
    "audio.convert": ("转换音频格式", "path audio_format", False),
    "audio.trim": ("裁剪音频片段", "path seconds duration", False),
    "audio.concat": ("拼接音频并统一采样率", "paths", False),
    "audio.volume": ("调整音频增益", "path gain_db", False),
    "audio.normalize": ("音频响度标准化", "path", False),
    "audio.denoise": ("音频频域降噪", "path", False),
    "diagram.flow": ("生成 SVG 流程图", "steps", False),
    "diagram.sequence": ("生成 SVG 时序图", "actors messages", False),
    "diagram.mindmap": ("生成 SVG 思维导图", "title steps", False),
    "diagram.drawio": ("生成可编辑 Draw.io 流程图", "steps", False),
    "mail.read": ("读取 EML 邮件正文及基础信息", "path", True),
    "mail.attachments": ("查看 EML 附件清单", "path", True),
    "mail.export_attachments": ("将 EML 附件打包为 ZIP", "path", False),
    "mail.draft": ("生成 EML 邮件草稿，不发送", "recipient subject text", False),
    "calendar.read": ("读取 ICS 日历事件", "path", True),
    "calendar.create": ("创建 ICS 日程文件，不发送邀请", "title start end location", False),
    "calendar.conflicts": ("检测 ICS 单次日程冲突", "paths", True),
    "calendar.merge": ("合并多个 ICS 日历并按 UID 去重", "paths", False),
}


def _str(n=128, low=1):
    return {"type": "string", "minLength": low, "maxLength": n}


def _number(low, high, kind="number"):
    return {"type": kind, "minimum": low, "maximum": high}


def _items(item, low=1, high=20):
    return {"type": "array", "minItems": low, "maxItems": high, "items": item}


def _enum(*values):
    return {"type": "string", "enum": list(values)}


_ENCODING = _enum("utf-8", "utf-8-sig", "gb18030", "utf-16")
FIELDS: dict[str, Any] = {
    "chunk_bytes": _number(1024, 16 * 1024**2, "integer"),
    "source_encoding": _ENCODING,
    "target_encoding": _ENCODING,
    "overlay": _str(512),
    "picture": _str(512),
    "header": _str(256, 0),
    "footer": _str(256, 0),
    "replacements": {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 50,
        "propertyNames": _str(),
        "additionalProperties": _str(1000, 0),
    },
    "series": _number(1, 1024, "integer"),
    "chart_type": _enum("bar", "line"),
    "choices": _items(_str(64)),
    "quality": _number(10, 95, "integer"),
    "axis": _enum("horizontal", "vertical"),
    "opacity": _number(0.05, 1),
    "brightness": _number(0.1, 3),
    "contrast": _number(0.1, 3),
    "speed": _number(0.5, 2),
    "gain_db": _number(-30, 12),
    "audio_format": _enum("wav", "mp3", "flac", "ogg"),
    "steps": _items(_str(80), 2, 24),
    "actors": {**_items(_str(40), 2, 8), "uniqueItems": True},
    "messages": _items(
        {
            "type": "object",
            "properties": {"sender": _str(40), "receiver": _str(40), "text": _str(100)},
            "required": ["sender", "receiver", "text"],
            "additionalProperties": False,
        },
        1,
        50,
    ),
    "recipient": _str(254),
    "subject": _str(256),
    "start": _str(48),
    "end": _str(48),
    "location": _str(512, 0),
}


def constrain(name, props):
    if name in {"file.text_diff", "word.compare"}:
        props["paths"] = _items(_str(512), 2, 2)
    elif "paths" in props:
        props["paths"] = _items(_str(512), 2, 8)
    if name == "image.contact_sheet":
        props["column"] = _number(1, 8, "integer")
        props["width"] = _number(32, 1024, "integer")
    if name == "ppt.table":
        props["rows"] = _items(
            _items({"type": ["string", "number", "boolean", "null"], "maxLength": 100}, 1, 8), 1, 14
        )
