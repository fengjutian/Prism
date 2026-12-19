"""文本切块。

原则：**按语义边界切，切不动了才按长度硬切**。段落 → 句子 → 硬切。
块之间保留少量重叠，避免答案正好落在切口两侧时检索不到。
"""

from __future__ import annotations

import re

_PARAGRAPH = re.compile(r"\n\s*\n")
_SENTENCE = re.compile(r"(?<=[。！？!?；;\n])")
_MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_CHAPTER_HEADING = re.compile(r"^第[0-9一二三四五六七八九十百千]+[章节篇部分]\s*.*$")


def _heading(line: str) -> tuple[int, str] | None:
    """识别标题行：Markdown 标题与中文「第 N 章/节」标题。

    只认这两种确定性写法，不做 NLP 猜测——误判会把正文切碎。
    """
    stripped = line.strip()
    markdown = _MARKDOWN_HEADING.match(stripped)
    if markdown:
        return len(markdown.group(1)), markdown.group(2).strip()
    if _CHAPTER_HEADING.match(stripped):
        return 1, stripped
    return None


def _split_sentences(text: str) -> list[str]:
    return [part for part in _SENTENCE.split(text) if part.strip()]


def _chunks_for_text(text: str, *, size: int, overlap: int) -> list[str]:
    normalized = text.strip()
    if not normalized:
        return []
    if len(normalized) <= size:
        return [normalized]

    # 先按段落粗分，再把过长的段落按句子拆，句子还长就硬切
    units: list[str] = []
    for paragraph in _PARAGRAPH.split(normalized):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= size:
            units.append(paragraph)
            continue
        for sentence in _split_sentences(paragraph):
            sentence = sentence.strip()
            if not sentence:
                continue
            if len(sentence) <= size:
                units.append(sentence)
            else:
                for start in range(0, len(sentence), size):
                    units.append(sentence[start : start + size])

    chunks: list[str] = []
    buffer = ""
    for unit in units:
        if not buffer:
            buffer = unit
            continue
        if len(buffer) + 1 + len(unit) <= size:
            buffer = f"{buffer}\n{unit}"
        else:
            chunks.append(buffer)
            tail = buffer[-overlap:] if overlap and len(buffer) > overlap else ""
            buffer = f"{tail}\n{unit}" if tail else unit
    if buffer.strip():
        chunks.append(buffer)
    return chunks


def chunk_text_sections(
    text: str, *, size: int = 800, overlap: int = 100
) -> list[tuple[str, str]]:
    """切块并记录每块所属的章节路径。

    返回 `(section, chunk)`；没有识别到标题时 section 为空串，切块结果与
    `chunk_text` 完全一致。标题行改变时强制换块，避免一段跨两个章节。
    """
    size = max(100, size)
    overlap = max(0, min(overlap, size // 2))

    normalized = (text or "").replace("\r\n", "\n").strip()
    if not normalized:
        return []
    if len(normalized) <= size and _heading(normalized.splitlines()[0]) is None:
        return [("", normalized)]

    segments: list[tuple[str, list[str]]] = []
    stack: list[tuple[int, str]] = []
    current: list[str] = []

    def flush() -> None:
        if current:
            section = " > ".join(title for _, title in stack)
            segments.append((section, current.copy()))
            current.clear()

    for line in normalized.split("\n"):
        detected = _heading(line)
        if detected is not None:
            flush()
            level, title = detected
            stack = [(lvl, name) for lvl, name in stack if lvl < level]
            stack.append((level, title))
            current.append(line)
            continue
        current.append(line)
    flush()

    chunks: list[tuple[str, str]] = []
    for section, lines in segments:
        body = "\n".join(lines).strip()
        for chunk in _chunks_for_text(body, size=size, overlap=overlap):
            chunks.append((section, chunk))
    return chunks


def chunk_text(text: str, *, size: int = 800, overlap: int = 100) -> list[str]:
    """把长文本切成不超过 `size` 字符的块，块间重叠 `overlap` 字符。"""
    return [chunk for _, chunk in chunk_text_sections(text, size=size, overlap=overlap)]
