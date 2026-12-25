"""文本切块与父段分组。

原则：**按语义边界切，切不动了才按长度硬切**。段落 → 句子 → 硬切。
块之间保留少量重叠，避免答案正好落在切口两侧时检索不到。

在此之上再分一层「父段」：带标题的条目、同级列表项与操作步骤各自保留
边界，父段内再切成小块。检索命中子块时按父段聚合，用组内最高分参与排序，
并把命中子块作为引用位置返回（见 `knowledge.search_chunks`）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PARAGRAPH = re.compile(r"\n\s*\n")
_SENTENCE = re.compile(r"(?<=[。！？!?；;\n])")
_MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_CHAPTER_HEADING = re.compile(r"^第[0-9一二三四五六七八九十百千]+[章节篇部分]\s*.*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_LIST_ITEM = re.compile(r"^( {0,3})(\d+[.)]|[-*+])\s+")

# 父段的字符上限。子块仍按库级 chunk_size 切；父段只决定检索时聚合的边界。
# 默认比 chunk_size 略大，让一个父段通常包含 1–2 个子块。
MAX_PARENT_CHARS = 1200


@dataclass(frozen=True)
class ChunkPiece:
    """一个子块及其开头属于上一块的重叠字符数。"""

    text: str
    overlap_chars: int = 0


@dataclass(frozen=True)
class ChunkGroup:
    """一个父段：同一分组边界内的若干子块。"""

    section: str
    text: str
    reason: str
    chunks: tuple[ChunkPiece, ...]


@dataclass(frozen=True)
class _Passage:
    section: str
    text: str
    reason: str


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


def _text_units(text: str, *, size: int) -> list[str]:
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
    return units


def _chunk_pieces(text: str, *, size: int, overlap: int) -> list[ChunkPiece]:
    units = _text_units(text, size=size)
    if not units:
        return []
    if len(units) == 1 and units[0] == text.strip():
        return [ChunkPiece(units[0], 0)]

    pieces: list[ChunkPiece] = []
    buffer = ""
    overlap_used = 0
    for unit in units:
        if not buffer:
            buffer = unit
            overlap_used = 0
            continue
        if len(buffer) + 1 + len(unit) <= size:
            buffer = f"{buffer}\n{unit}"
        else:
            pieces.append(ChunkPiece(buffer, overlap_used))
            tail = buffer[-overlap:] if overlap and len(buffer) > overlap else ""
            buffer = f"{tail}\n{unit}" if tail else unit
            overlap_used = (len(tail) + 1) if tail else 0
    if buffer.strip():
        pieces.append(ChunkPiece(buffer, overlap_used))
    return pieces


def _chunks_for_text(text: str, *, size: int, overlap: int) -> list[str]:
    return [piece.text for piece in _chunk_pieces(text, size=size, overlap=overlap)]


def _join_pieces(pieces: list[ChunkPiece]) -> str:
    """按子块拼回干净的父段文本，去掉块间重叠。"""
    if not pieces:
        return ""
    parts = [pieces[0].text]
    for piece in pieces[1:]:
        skip = max(0, min(piece.overlap_chars, len(piece.text)))
        parts.append(piece.text[skip:])
    return "\n".join(part for part in parts if part)


def _structural_blocks(text: str):
    """把文本拆成标题、列表项、代码块与普通段落四类结构块。"""
    lines = text.split("\n")
    index = 0
    total = len(lines)
    while index < total:
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        fence = _FENCE.match(line)
        if fence:
            marker = fence.group(1)
            block = [line]
            index += 1
            while index < total:
                block.append(lines[index])
                if lines[index].strip().startswith(marker):
                    index += 1
                    break
                index += 1
            yield "fence", "\n".join(block), None
            continue
        detected = _heading(line)
        if detected is not None:
            yield "heading", line.strip(), detected
            index += 1
            continue
        item = _LIST_ITEM.match(line)
        if item:
            base_indent = len(item.group(1))
            block = [line]
            index += 1
            while index < total:
                following = lines[index]
                if not following.strip():
                    look = index
                    while look < total and not lines[look].strip():
                        look += 1
                    if look < total and len(lines[look]) - len(lines[look].lstrip()) > base_indent:
                        block.extend(lines[index:look])
                        index = look
                        continue
                    break
                indent = len(following) - len(following.lstrip())
                continuation = indent > 0 and not _heading(following) and not _LIST_ITEM.match(following)
                if indent > base_indent or continuation:
                    block.append(following)
                    index += 1
                    continue
                break
            yield "item", "\n".join(block), None
            continue
        block = []
        while index < total:
            current = lines[index]
            if (
                not current.strip()
                or _heading(current) is not None
                or _FENCE.match(current)
                or _LIST_ITEM.match(current)
            ):
                break
            block.append(current)
            index += 1
        if block:
            yield "prose", "\n".join(block), None


def _passages(text: str, *, cap: int) -> list[_Passage]:
    """按标题、列表项与长度上限把文本拆成父段。"""
    result: list[_Passage] = []
    stack: list[tuple[int, str]] = []
    section = ""
    pending_heading = ""
    current: list[str] = []
    current_section = ""
    current_reason = "document"

    def flush() -> None:
        nonlocal current, current_section, current_reason
        body = "\n".join(current).strip()
        if body:
            result.append(_Passage(current_section, body, current_reason))
        current = []
        current_section = ""
        current_reason = "document"

    def emit(block: str, section_name: str, reason: str, head: str = "") -> None:
        nonlocal current, current_section, current_reason
        body = f"{head}\n{block}" if head else block
        pieces = _chunks_for_text(body, size=cap, overlap=0) if len(body) > cap else [body]
        for piece_index, piece in enumerate(pieces):
            if not piece.strip():
                continue
            piece_reason = reason if piece_index == 0 else "limit"
            if current:
                candidate = "\n".join([*current, piece])
                if current_section == section_name and len(candidate) <= cap:
                    current.append(piece)
                    continue
                exceeded = current_section == section_name and len(candidate) > cap
                flush()
                if exceeded:
                    piece_reason = "limit"
            current_section = section_name
            current_reason = ("document" if piece_reason == "prose" and not result else piece_reason)
            current.append(piece)

    for kind, block, heading in _structural_blocks(text):
        if kind == "heading":
            flush()
            level, title = heading
            stack = [(lvl, name) for lvl, name in stack if lvl < level]
            stack.append((level, title))
            section = " > ".join(name for _, name in stack)
            pending_heading = f"{pending_heading}\n{block}" if pending_heading else block
            continue
        head, pending_heading = pending_heading, ""
        if kind == "item":
            flush()
            emit(block, section, "item", head)
            flush()
        elif kind == "fence":
            flush()
            emit(block, section, "section" if head else "prose", head)
        else:
            emit(block, section, "section" if head else "prose", head)
    flush()
    if pending_heading:
        flush()
        result.append(_Passage(section, pending_heading, "section"))
    return result


def chunk_text_sections(text: str, *, size: int = 800, overlap: int = 100) -> list[tuple[str, str]]:
    """切块并记录每块所属的章节路径。

    返回 `(section, chunk)`；没有识别到标题时 section 为空串，切块结果与
    `chunk_text` 完全一致。标题行改变时强制换块，避免一段跨两个章节。
    """
    return [
        (group.section, piece.text)
        for group in chunk_document(text, size=size, overlap=overlap)
        for piece in group.chunks
    ]


def chunk_document(text: str, *, size: int = 800, overlap: int = 100) -> list[ChunkGroup]:
    """按父段组织切块结果。

    每个父段记录章节路径、分组依据（document / section / item / limit）
    与父段全文；子块保留原始文本与重叠字符数。
    """
    size = max(100, size)
    overlap = max(0, min(overlap, size // 2))
    normalized = (text or "").replace("\r\n", "\n").strip()
    if not normalized:
        return []
    groups: list[ChunkGroup] = []
    for passage in _passages(normalized, cap=max(MAX_PARENT_CHARS, size)):
        pieces = _chunk_pieces(passage.text, size=size, overlap=overlap)
        if not pieces:
            continue
        groups.append(
            ChunkGroup(
                section=passage.section,
                text=_join_pieces(pieces),
                reason=passage.reason,
                chunks=tuple(pieces),
            )
        )
    return groups


def chunk_text(text: str, *, size: int = 800, overlap: int = 100) -> list[str]:
    """把长文本切成不超过 `size` 字符的块，块间重叠 `overlap` 字符。"""
    return [chunk for _, chunk in chunk_text_sections(text, size=size, overlap=overlap)]
