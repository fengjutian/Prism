"""二进制读取守卫：拦住「把二进制当文本读」的两条入口。

**为什么需要它**：文本解码链的最后兜底是 latin-1，而 latin-1 对任意字节
都不会失败——于是任何二进制（PNG / PDF / ELF……）都能被「解码」成一段乱码
文本，再被写进 `Message.content`、进模型上下文。这里补上判断：
**先看字节本身，再看文件名**。

判定顺序（先命中先用）：

1. **魔数（magic bytes）** —— 主判据。文件头是确定的，比扩展名可靠：
   ``a.txt`` 里装的可以是 PNG，``chart.png`` 里装的可以是文本。
2. **NUL 字节启发式** —— 前 8 KiB 内出现 ``b"\\x00"`` 就判二进制。
   这一条能抓到魔数表以外的格式（私有格式、编译产物、部分序列化数据）。
3. **扩展名** —— 只用来把类别名说得更准（``.docx`` 其实是 ZIP，但要说成
   「Office 文档」），**不参与**「是不是二进制」的判断：不能单靠扩展名
   把文本文件判成二进制。

刻意**不用**「解码失败」当判据：latin-1 永远不会失败，那正是漏洞的根源。

**取舍**：两字节签名（``BM`` / ``MZ``）只看头两个字节，理论上会把以这两个
字母开头的文本误判成图片或可执行文件。这里选择「宁可多拦一次」——
多拦的代价是用户看到一条 415，漏放的代价是二进制被当乱码读进模型上下文。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import AppError, ErrorCode

# NUL 字节的探测窗口：只看文件头 8 KiB，避免为了判类型把整个大文件读进内存。
_NUL_WINDOW = 8 * 1024

# 类别 → 给用户看的中文说明
_KIND_LABELS: dict[str, str] = {
    "image": "图片文件",
    "pdf": "PDF 文档",
    "office": "Office 文档",
    "archive": "压缩包",
    "executable": "可执行文件",
    "media": "音视频文件",
    "binary": "二进制文件",
}

# 扩展名 → 类别。**只用于把类别名说准**，不用于判断是不是二进制。
_SUFFIX_KINDS: dict[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".webp": "image",
    ".bmp": "image",
    ".tif": "image",
    ".tiff": "image",
    ".ico": "image",
    ".heic": "image",
    ".avif": "image",
    ".pdf": "pdf",
    ".doc": "office",
    ".docx": "office",
    ".xls": "office",
    ".xlsx": "office",
    ".ppt": "office",
    ".pptx": "office",
    ".odt": "office",
    ".ods": "office",
    ".odp": "office",
    ".zip": "archive",
    ".tar": "archive",
    ".gz": "archive",
    ".tgz": "archive",
    ".bz2": "archive",
    ".xz": "archive",
    ".7z": "archive",
    ".rar": "archive",
    ".jar": "archive",
    ".exe": "executable",
    ".dll": "executable",
    ".so": "executable",
    ".dylib": "executable",
    ".msi": "executable",
    ".elf": "executable",
    ".mp3": "media",
    ".wav": "media",
    ".ogg": "media",
    ".flac": "media",
    ".m4a": "media",
    ".mp4": "media",
    ".mov": "media",
    ".avi": "media",
    ".mkv": "media",
    ".webm": "media",
}

# HEIF/AVIF 的 ftyp 品牌：这几个是图片，不是视频。
_HEIF_BRANDS = frozenset({b"heic", b"heix", b"heim", b"heis", b"hevm", b"mif1", b"msf1", b"avif"})

# ZIP 容器里的 Office 标记：docx/xlsx/pptx 都是 ZIP 打的包。
_OFFICE_ZIP_MARKERS = (b"word/", b"xl/", b"ppt/")


@dataclass(frozen=True)
class _Detection:
    """一次判定的结果。`basis` 是给用户看的判定依据。"""

    kind: str
    media_type: str
    basis: str


def _suffix_of(filename: str) -> str:
    """取小写扩展名（含点），没有扩展名返回空串。"""
    if "." not in filename:
        return ""
    return ("." + filename.rsplit(".", 1)[-1]).lower()


def _magic(data: bytes) -> _Detection | None:
    """按文件头判断类别；认不出返回 None。

    顺序有讲究：更具体的签名放前面（RIFF 要看第 8~12 字节，
    ftyp 要看第 4~8 字节），否则会被更短的签名抢走。
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return _Detection("image", "image/png", "文件头是 PNG 魔数")
    if data.startswith(b"\xff\xd8\xff"):
        return _Detection("image", "image/jpeg", "文件头是 JPEG 魔数")
    if data.startswith(b"GIF8"):
        return _Detection("image", "image/gif", "文件头是 GIF 魔数")
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return _Detection("image", "image/webp", "文件头是 WEBP 魔数")
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return _Detection("media", "audio/wav", "文件头是 WAV 魔数")
    if data.startswith(b"RIFF") and data[8:12] == b"AVI ":
        return _Detection("media", "video/x-msvideo", "文件头是 AVI 魔数")
    if data.startswith(b"II*\x00") or data.startswith(b"MM\x00*"):
        return _Detection("image", "image/tiff", "文件头是 TIFF 魔数")
    if data.startswith(b"\x00\x00\x01\x00"):
        return _Detection("image", "image/x-icon", "文件头是 ICO 魔数")
    if data.startswith(b"BM"):
        return _Detection("image", "image/bmp", "文件头是 BMP 魔数")
    if data.startswith(b"%PDF"):
        return _Detection("pdf", "application/pdf", "文件头是 PDF 魔数")
    if data.startswith(b"PK\x03\x04"):
        return _Detection("archive", "application/zip", "文件头是 ZIP 魔数")
    if data.startswith(b"\x1f\x8b"):
        return _Detection("archive", "application/gzip", "文件头是 GZIP 魔数")
    if data.startswith(b"7z\xbc\xaf\x27\x1c"):
        return _Detection("archive", "application/x-7z-compressed", "文件头是 7z 魔数")
    if data.startswith(b"Rar!"):
        return _Detection("archive", "application/vnd.rar", "文件头是 RAR 魔数")
    if data.startswith(b"\x7fELF"):
        return _Detection("executable", "application/x-elf", "文件头是 ELF 魔数")
    if data.startswith(b"MZ"):
        return _Detection(
            "executable",
            "application/vnd.microsoft.portable-executable",
            "文件头是 PE（MZ）魔数",
        )
    if data.startswith(b"OggS"):
        return _Detection("media", "audio/ogg", "文件头是 OGG 魔数")
    if data.startswith(b"fLaC"):
        return _Detection("media", "audio/flac", "文件头是 FLAC 魔数")
    if len(data) >= 12 and data[4:8] == b"ftyp":
        if data[8:12] in _HEIF_BRANDS:
            return _Detection("image", "image/heic", "文件头是 HEIF/AVIF 魔数")
        return _Detection("media", "video/mp4", "文件头是 MP4 魔数")
    return None


def _looks_like_office_zip(data: bytes) -> bool:
    """ZIP 里有没有 Office 的目录标记（docx/xlsx/pptx）。"""
    head = data[:_NUL_WINDOW]
    return any(marker in head for marker in _OFFICE_ZIP_MARKERS)


def _refine(detection: _Detection, filename: str, data: bytes) -> _Detection:
    """用扩展名把类别名说准——**不改变**「是不是二进制」的结论。"""
    suffix_kind = _SUFFIX_KINDS.get(_suffix_of(filename))
    if detection.kind == "archive":
        # docx/xlsx/pptx 都是 ZIP 打的包：说成「Office 文档」比「压缩包」准。
        if suffix_kind == "office" or _looks_like_office_zip(data):
            return _Detection(
                "office",
                detection.media_type,
                f"{detection.basis}，内容是 Office 文档",
            )
        return detection
    if detection.kind == "binary" and suffix_kind is not None and suffix_kind != "image":
        # 没有图片魔数就不能因为后缀叫 .png 就说它是图片；
        # 其余类别（pdf/zip/exe…）可以用后缀补充说明。
        return _Detection(suffix_kind, detection.media_type, detection.basis)
    return detection


def _detect(data: bytes, filename: str) -> _Detection | None:
    """内部判定：返回类别与依据；不是二进制返回 None。"""
    if not data:
        return None
    found = _magic(data)
    if found is not None:
        return _refine(found, filename, data)
    if b"\x00" in data[:_NUL_WINDOW]:
        return _refine(
            _Detection(
                "binary",
                "application/octet-stream",
                f"文件头 {_NUL_WINDOW} 字节内含 NUL 字节",
            ),
            filename,
            data,
        )
    return None


def detect_binary(data: bytes, filename: str = "") -> str | None:
    """这段字节是不是二进制；是的话返回类别，不是返回 None。

    类别取值：``image`` / ``pdf`` / ``office`` / ``archive`` /
    ``executable`` / ``media`` / ``binary``。
    """
    detection = _detect(data, filename)
    return detection.kind if detection is not None else None


def is_image(data: bytes, filename: str = "") -> bool:
    """是不是图片。**只看魔数**：``.png`` 里装的可以是文本，``.txt`` 里装的可以是 PNG。"""
    detection = _detect(data, filename)
    return detection is not None and detection.kind == "image"


def image_media_type(data: bytes) -> str | None:
    """图片的 MIME 类型；不是图片返回 None。"""
    detection = _detect(data, "")
    if detection is None or detection.kind != "image":
        return None
    return detection.media_type


def describe_binary(kind: str) -> str:
    """给用户看的中文说明。"""
    return _KIND_LABELS.get(kind, _KIND_LABELS["binary"])


def assert_text_readable(data: bytes, filename: str = "") -> None:
    """这段字节不能按文本读，就抛 415。

    消息里只有文件名、类别与判定依据——**绝不回显字节内容**：
    把二进制内容回显进错误消息，等于把它抄进日志与前端。
    """
    detection = _detect(data, filename)
    if detection is None:
        return
    name = filename or "未命名文件"
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        f"文件「{name}」是{describe_binary(detection.kind)}，不能按文本读取"
        f"（判定依据：{detection.basis}）",
        status_code=415,
    )
