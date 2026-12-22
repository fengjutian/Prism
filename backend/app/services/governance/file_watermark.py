"""文件级不可见水印（P2）。

与 `X-Content-Watermark` 响应头不同，这里把指纹**写进文件本身**：

- 纯文本（`.txt` / `.md` / `.log`）：末尾追加零宽字符编码的 token；
- OOXML（`.docx` / `.xlsx` / `.pptx`）：ZIP 内加 `prism-fingerprint.json`；
- PNG：LSB 隐写（RGB 通道最低位），不改变视觉；
- PDF：写入 `/Keywords` 元数据。

失败不阻断下载：调用方回退原文件，响应头仍带指纹。水印是**线索级**的，
不承诺抗重编码/抗截图，也不做不可抵赖签名。
"""

from __future__ import annotations

import io
import json
import struct
import zipfile
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL.Image import Image as PillowImage

_load_image = partial(import_module, "PIL.Image")
_load_pypdf = partial(import_module, "pypdf")

TEXT_SUFFIXES = {".txt", ".md", ".log"}
OOXML_SUFFIXES = {".docx", ".xlsx", ".pptx"}
_MARK = "\u2063\u2063"
_ZERO = "\u200b"
_ONE = "\u200c"
_PNG_MAGIC = b"PRISM1"


def _bits(payload: bytes) -> str:
    return "".join(f"{byte:08b}" for byte in payload)


def _text_embed(data: bytes, token: str) -> bytes | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if _MARK in text:
        return data
    payload = token.encode("utf-8")
    zero = "".join(_ZERO if bit == "0" else _ONE for bit in _bits(struct.pack("!I", len(payload)) + payload))
    return (text + _MARK + zero + _MARK).encode("utf-8")


def _text_extract(data: bytes) -> str | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    parts = text.split(_MARK)
    if len(parts) < 3:
        return None
    zero = parts[-2]
    bits = "".join("0" if char == _ZERO else "1" for char in zero if char in (_ZERO, _ONE))
    if len(bits) < 32:
        return None
    length = struct.unpack("!I", bytes(int(bits[index : index + 8], 2) for index in range(0, 32, 8)))[0]
    body = bits[32 : 32 + length * 8]
    if len(body) < length * 8:
        return None
    payload = bytes(int(body[index : index + 8], 2) for index in range(0, len(body), 8))
    return payload.decode("utf-8", errors="replace")


def _zip_embed(data: bytes, token: str) -> bytes | None:
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return None
    output = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as target,
    ):
        for item in source.infolist():
            if item.filename == "prism-fingerprint.json":
                continue
            target.writestr(item, source.read(item.filename))
        target.writestr(
            "prism-fingerprint.json",
            json.dumps({"format": "prism-wm.v1", "token": token}, ensure_ascii=False),
        )
    return output.getvalue()


def _zip_extract(data: bytes) -> str | None:
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            payload = json.loads(archive.read("prism-fingerprint.json"))
    except (KeyError, ValueError, zipfile.BadZipFile):
        return None
    return str(payload.get("token") or "") or None


def _png_embed(data: bytes, token: str) -> bytes | None:
    try:
        Image = _load_image()
    except Exception:  # noqa: BLE001 - 可选依赖
        return None
    try:
        image: PillowImage = Image.open(io.BytesIO(data))
        if image.format != "PNG":
            return None
        image = image.convert("RGBA")
    except Exception:  # noqa: BLE001 - 不是可解析图片就跳过
        return None
    payload = _PNG_MAGIC + struct.pack("!I", len(token.encode("utf-8"))) + token.encode("utf-8")
    bits = _bits(payload)
    width, height = image.size
    raw = bytearray(image.tobytes())
    if (len(raw) // 4) * 3 < len(bits):
        return None
    cursor = 0
    for offset in range(0, len(raw), 4):
        for channel in range(3):
            if cursor < len(bits):
                raw[offset + channel] = (raw[offset + channel] & 0xFE) | int(bits[cursor])
                cursor += 1
    image = Image.frombytes("RGBA", (width, height), bytes(raw))
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _png_extract(data: bytes) -> str | None:
    try:
        Image = _load_image()
    except Exception:  # noqa: BLE001
        return None
    try:
        image = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception:  # noqa: BLE001
        return None
    raw = image.tobytes()
    bits = "".join(str(raw[offset + channel] & 1) for offset in range(0, len(raw), 4) for channel in range(3))
    if len(bits) < 48:
        return None
    marker = bytes(int(bits[index : index + 8], 2) for index in range(0, 48, 8))
    if marker != _PNG_MAGIC:
        return None
    length = struct.unpack("!I", bytes(int(bits[index : index + 8], 2) for index in range(48, 80, 8)))[0]
    body = bits[80 : 80 + length * 8]
    if len(body) < length * 8:
        return None
    payload = bytes(int(body[index : index + 8], 2) for index in range(0, len(body), 8))
    return payload.decode("utf-8", errors="replace")


def _pdf_embed(data: bytes, token: str) -> bytes | None:
    try:
        PdfReader = _load_pypdf().PdfReader
        PdfWriter = _load_pypdf().PdfWriter
    except Exception:  # noqa: BLE001 - 可选依赖
        return None
    try:
        reader = PdfReader(io.BytesIO(data))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        metadata = {str(key): str(value) for key, value in (reader.metadata or {}).items()}
        metadata["/Keywords"] = token
        writer.add_metadata(metadata)
        output = io.BytesIO()
        writer.write(output)
        return output.getvalue()
    except Exception:  # noqa: BLE001 - 加密/损坏的 PDF 原样下载
        return None


def _pdf_extract(data: bytes) -> str | None:
    try:
        PdfReader = _load_pypdf().PdfReader
    except Exception:  # noqa: BLE001
        return None
    try:
        reader = PdfReader(io.BytesIO(data))
        metadata: dict[str, Any] = dict(reader.metadata or {})
        return str(metadata.get("/Keywords") or "") or None
    except Exception:  # noqa: BLE001
        return None


def embed(data: bytes, filename: str, token: str) -> bytes | None:
    """把 token 写进文件；格式不支持或失败返回 None。"""
    suffix = Path(filename).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return _text_embed(data, token)
    if suffix in OOXML_SUFFIXES:
        return _zip_embed(data, token)
    if suffix == ".png":
        return _png_embed(data, token)
    if suffix == ".pdf":
        return _pdf_embed(data, token)
    return None


def extract(data: bytes, filename: str) -> str | None:
    """测试与审计用：从文件里读回 token。"""
    suffix = Path(filename).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return _text_extract(data)
    if suffix in OOXML_SUFFIXES:
        return _zip_extract(data)
    if suffix == ".png":
        return _png_extract(data)
    if suffix == ".pdf":
        return _pdf_extract(data)
    return None
