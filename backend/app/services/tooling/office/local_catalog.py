"""Fixed local document operations. No client-controlled commands or output paths."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition
from app.services.tooling import api_examples, developer_catalog, quality_catalog
from app.services.tooling.office import advanced_catalog, pro_catalog

ARCHIVES = {
    "archive7z.create": ("7z 创建", "files password_ref", False),
    "archive7z.list": ("7z 查看文件清单", "path password_ref", True),
    "archive7z.read_text": ("7z 预览 UTF-8 文本", "path member password_ref", True),
    "archive7z.verify": ("7z 校验文件完整性", "path password_ref", True),
    "archive7z.extract": ("7z 解压到产物中心", "path members password_ref", False),
    "rar.list": ("RAR 查看文件清单", "path password_ref", True),
    "rar.read_text": ("RAR 预览 UTF-8 文本", "path member password_ref", True),
    "rar.verify": ("RAR 校验文件完整性", "path password_ref", True),
    "rar.extract": ("RAR 解压到产物中心", "path members password_ref", False),
    "zip_aes.create": ("加密 ZIP 创建", "files password_ref", False),
    "zip_aes.list": ("加密 ZIP 查看文件清单", "path password_ref", True),
    "zip_aes.read_text": ("加密 ZIP 预览 UTF-8 文本", "path member password_ref", True),
    "zip_aes.verify": ("加密 ZIP 校验文件完整性", "path password_ref", True),
    "zip_aes.extract": ("加密 ZIP 解压到产物中心", "path members password_ref", False),
}
PASSWORD_PATTERN = r"^\{\{secret:[A-Za-z][A-Za-z0-9_.-]{0,119}\}\}$"


def archive_arguments(name, args):
    """Keep invalid plaintext credentials out of invocation and approval records."""
    if name not in ARCHIVES:
        return args
    allowed = ARCHIVES[name][1].split()
    if not set(args).issubset(allowed):
        return {"invalid_argument": True}
    if "password_ref" in args and not re.fullmatch(PASSWORD_PATTERN, str(args["password_ref"])):
        return {"invalid_password_ref": True}
    for key, value in args.items():
        if key != "password_ref" and "{{secret:" in str(value):
            return {"invalid_argument": True}
    return args


DATA_TOOLS = {
    "file.checksum": ("文件 SHA-256 校验值和字节数", "path", True),
    "file.compare": ("逐字节比较两个文件并报告首次差异位置", "paths", True),
    "file.duplicates": ("在指定文件中查找重复内容", "files", True),
    "data.inspect": ("查看表格字段、行数和空值数量", "path", True),
    "data.convert": ("转换 CSV、TSV、JSON 和 JSONL，可导出 XLSX", "path output", False),
    "data.merge": ("按表头合并多个表格", "paths output", False),
    "data.deduplicate": ("按指定列去重，保留首行", "path columns output", False),
    "data.select": ("选择列并重新排序", "path columns output", False),
    "data.filter": ("按字段精确匹配筛选记录", "path field value output", False),
    "data.sort": ("按字段升序或降序排列记录", "path field descending output", False),
}

BASE_TOOLS = {
    **ARCHIVES,
    **DATA_TOOLS,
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
TOOLS = {
    **advanced_catalog.TOOLS,
    **pro_catalog.TOOLS,
    **developer_catalog.LOCAL,
    **api_examples.TOOLS,
    **quality_catalog.TOOLS,
    **BASE_TOOLS,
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
    **advanced_catalog.FIELDS,
    **pro_catalog.FIELDS,
    **developer_catalog.FIELDS,
    **api_examples.FIELDS,
    **quality_catalog.FIELDS,
    "output": {"type": "string", "enum": ["csv", "tsv", "json", "jsonl", "xlsx"]},
    "columns": {**_list(_string(128), 100), "uniqueItems": True},
    "field": _string(128),
    "value": {"type": ["string", "number", "boolean", "null"], "maxLength": 32000},
    "descending": {"type": "boolean"},
    "password_ref": {"type": "string", "pattern": PASSWORD_PATTERN, "description": "{{secret:ARCHIVE_PASSWORD}}"},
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
    catalog = {**TOOLS, **developer_catalog.WINDOWS}
    existing = set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(catalog))))
    for name, (desc, keys, read) in catalog.items():
        if name in existing:
            continue
        props = {k: FIELDS[k] for k in keys.split()}
        native = name in developer_catalog.WINDOWS
        if native or name in developer_catalog.LOCAL:
            developer_catalog.constrain(name, props)
        if name in pro_catalog.TOOLS:
            pro_catalog.constrain(name, props)
        if name in advanced_catalog.TOOLS:
            advanced_catalog.constrain(name, props)
        if name == "file.compare":
            props["paths"] = {**props["paths"], "minItems": 2, "maxItems": 2}
        if name == "data.merge":
            props["paths"] = {**props["paths"], "minItems": 2, "uniqueItems": True}
        if name.startswith("data."):
            desc += "。输入 UTF-8 CSV、TSV、JSON 对象数组或 JSONL"
        if name == "excel.read":
            props.update(width=_int(50), height=_int(200))
        if name == "video.resize":
            props.update(width=_int(1920, 16))
        schema = _object(props)
        if name in quality_catalog.TOOLS:
            quality_catalog.constrain(name, props)
        if name in {"api.request", "api.assert_response"}:
            props.update(api_examples.EXTRA)
        if name in ARCHIVES:
            if name != "zip_aes.create":
                schema["required"].remove("password_ref")
            for field in ("files", "members"):
                if field in props:
                    props[field] = {**props[field], "maxItems": 50}
            if "members" in props:
                schema["required"].remove("members")
            desc += "。密码仅通过 password_ref 引用已绑定凭据"
        if name in {"zip.extract", "tar.extract"}:
            schema["required"] = ["path"]
            props["members"] = {**props["members"], "maxItems": 50}
        db.add(
            ToolDefinition(
                name=name,
                description=desc
                + (
                    "。仅限本 Agent 的临时 Mock 服务。"
                    if name in api_examples.LIVE
                    else "。仅限管理员绑定的 Windows 窗口，需审批。"
                    if native
                    else "。只读授权目录。"
                    if read
                    else "。生成新产物，保留原文件。"
                ),
                execution_type="builtin",
                enabled=True,
                read_only=read,
                requires_approval=native,
                input_schema=schema,
                timeout_seconds=90,
            )
        )
    db.flush()
