"""Fixed local document operations. No client-controlled commands or output paths."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition

TOOLS = {
    "tar.create": ("打包 TAR 或 TAR.GZ", "files compression", False),
    "tar.list": ("查看 TAR 文件列表", "path", True),
    "tar.read_text": ("预览 TAR 内 UTF-8 文本", "path member", True),
    "tar.extract": ("解压 TAR 或 TGZ 到产物中心，省略 members 提取全部", "path members", False),
    "tar.to_zip": ("TAR 转 ZIP", "path", False),
    "zip.to_tar": ("ZIP 转 TAR 或 TAR.GZ", "path compression", False),
    "gzip.compress": ("GZIP 单文件压缩", "path", False),
    "gzip.decompress": ("解压 GZ 单文件", "path", False),
    "gzip.verify": ("检查 GZIP 完整性", "path", True),
    "zip.list": ("ZIP 列出文件名和压缩前后大小", "path", True),
    "zip.verify": ("ZIP 逐文件校验 CRC 完整性", "path", True),
    "zip.read_text": ("ZIP 预览指定成员的 UTF-8 文本", "path member", True),
    "zip.create": ("ZIP 按相对路径打包项目文件", "files", False),
    "zip.extract": ("ZIP 解压指定文件或全部文件到产物中心，省略 members 提取全部", "path members", False),
    "zip.add": ("ZIP 追加项目文件到压缩包副本", "path files", False),
    "zip.remove": ("ZIP 从副本移除指定文件", "path members", False),
    "pdf.info": ("PDF 页数和页面尺寸", "path", True),
    "pdf.text": ("PDF 按页提取文本", "path page", True),
    "pdf.select": ("PDF 提取或重排页面", "path pages", False),
    "pdf.merge": ("PDF 合并文件", "paths", False),
    "pdf.rotate": ("PDF 旋转指定页面", "path pages angle", False),
    "pdf.images": ("图片合成 PDF", "paths", False),
    "word.info": ("Word 统计段落和表格", "path", True),
    "word.read": ("Word 读取正文段落", "path", True),
    "word.tables": ("Word 读取表格", "path", True),
    "word.create": ("Word 创建文档", "title text", False),
    "word.append": ("Word 追加段落", "path text", False),
    "word.replace": ("Word 替换正文文字", "path old new", False),
    "word.add_table": ("Word 追加表格", "path rows", False),
    "excel.sheets": ("Excel 查看工作表和尺寸", "path", True),
    "excel.read": ("Excel 读取单元格区域", "path sheet row column height width", True),
    "excel.create": ("Excel 创建工作簿", "sheet rows", False),
    "excel.write": ("Excel 写入单元格区域", "path sheet row column rows", False),
    "excel.add_sheet": ("Excel 新增工作表", "path sheet rows", False),
    "excel.csv": ("Excel 导出 CSV", "path sheet", False),
    "excel.summary": ("Excel 数值列统计", "path sheet column", True),
    "ppt.info": ("PPT 查看页数和画布尺寸", "path", True),
    "ppt.read": ("PPT 读取幻灯片文字", "path page", True),
    "ppt.notes": ("PPT 读取演讲备注", "path page", True),
    "ppt.create": ("PPT 创建演示文稿", "slides", False),
    "ppt.append": ("PPT 追加幻灯片", "path slides", False),
    "ppt.replace": ("PPT 替换幻灯片文本", "path old new", False),
    "image.info": ("图片查看尺寸和格式", "path", True),
    "image.resize": ("图片等比缩放", "path width height", False),
    "image.crop": ("图片裁剪", "path x y width height", False),
    "image.rotate": ("图片顺时针旋转", "path angle", False),
    "image.convert": ("图片转换格式", "path format", False),
    "image.join": ("图片横向拼接", "paths", False),
    "video.info": ("视频查看编码尺寸和时长", "path", True),
    "video.frame": ("视频提取指定帧", "path seconds", False),
    "video.trim": ("视频剪辑片段", "path seconds duration", False),
    "video.resize": ("视频等比缩放", "path width", False),
    "video.mute": ("视频移除音轨", "path", False),
    "video.gif": ("视频片段转 GIF", "path seconds duration", False),
}
READ = {name for name, (_, _, read) in TOOLS.items() if read}


def _string(size: int, minimum: int = 1) -> dict:
    return {"type": "string", "minLength": minimum, "maxLength": size}


def _int(size: int, minimum: int = 1) -> dict:
    return {"type": "integer", "minimum": minimum, "maximum": size}


def _list(items: dict, size: int) -> dict:
    return {"type": "array", "minItems": 1, "maxItems": size, "items": items}


def _object(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


FIELDS: dict[str, Any] = {
    "compression": {"type": "string", "enum": ["none", "gzip"]},
    "files": {**_list(_string(400), 200), "uniqueItems": True},
    "members": {**_list(_string(400), 200), "uniqueItems": True},
    "member": _string(400),
    "path": _string(512),
    "paths": _list(_string(512), 8),
    "page": _int(500),
    "pages": _list(_int(500), 100),
    "angle": {"type": "integer", "enum": [90, 180, 270]},
    "title": _string(256),
    "text": _string(16000),
    "old": _string(256),
    "new": _string(512, 0),
    "sheet": _string(31),
    "row": _int(100000),
    "column": _int(1024),
    "rows": _list(_list({"type": ["string", "number", "boolean", "null"], "maxLength": 512}, 50), 200),
    "slides": _list(_object({"title": _string(256), "text": _string(2000, 0)}), 30),
    "width": _int(4096),
    "height": _int(4096),
    "x": _int(16000, 0),
    "y": _int(16000, 0),
    "format": {"type": "string", "enum": ["png", "jpeg", "webp"]},
    "seconds": {"type": "number", "minimum": 0, "maximum": 86400},
    "duration": {"type": "number", "minimum": 0.1, "maximum": 30},
}


def register(db: Session) -> None:
    existing = set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(TOOLS))))
    for name, (desc, keys, read) in TOOLS.items():
        if name in existing:
            continue
        props = {k: FIELDS[k] for k in keys.split()}
        if name == "excel.read":
            props.update(width=_int(50), height=_int(200))
        if name == "video.resize":
            props.update(width=_int(1920, 16))
        schema = _object(props)
        if name in {"zip.extract", "tar.extract"}:
            schema["required"] = ["path"]
            props["members"] = {**props["members"], "maxItems": 50}
        db.add(
            ToolDefinition(
                name=name,
                description=desc + ("。只读授权目录。" if read else "。生成新产物，保留原文件。"),
                execution_type="builtin",
                enabled=True,
                read_only=read,
                requires_approval=False,
                input_schema=schema,
                timeout_seconds=90,
            )
        )
    db.flush()
