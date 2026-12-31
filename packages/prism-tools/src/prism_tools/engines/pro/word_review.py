"""Bounded editorial signals. These checks never infer whether claims are true."""

import re
from collections import Counter

from docx.table import Table

_SLOT = re.compile(r"\{\{[^{}\n]{1,100}\}\}")
_DRAFT = re.compile(r"待补充|待填写|待完善|待确认|\b(?:TODO|TBD|FIXME)\b", re.I)
_SOURCE = re.compile(r"来源|出处|参考文献|引自|https?://|\[\d{1,4}\]|\b(?:source|doi|references?)\b", re.I)
_CLAIM = re.compile(r"\d[\d,.]*\s*(?:%|％|万元|亿元|百分点|\bpercent\b)", re.I)
_CODE = re.compile(r"^(?:#{1,6}\s+|[|]\s*:?-{3,}:?\s*[|])")


def review_document(doc):
    counts = Counter()
    findings = []
    seen = {}
    chapter = block = completed = 0
    has_body = False
    claim = None
    source = False

    def flag(code, index, **details):
        counts[code] += 1
        if len(findings) < 50:
            findings.append({"issue": code, "chapter": chapter, "block": index, **details})

    def finish():
        nonlocal completed
        if chapter:
            if has_body:
                completed += 1
            else:
                flag("empty_chapter", start)
        if claim is not None and not source:
            flag("check_numeric_source", claim)

    start = 0
    for block, element in enumerate(doc.iter_inner_content(), 1):
        table = isinstance(element, Table)
        if table:
            parts = [p.text for row in element.rows for cell in row.cells for p in cell.paragraphs]
            text = "\n".join(parts).strip()
            style = ""
        else:
            style = element.style.style_id if element.style else ""
            text = element.text.strip()
        if style == "Heading1":
            finish()
            chapter += 1
            start = block
            has_body = source = False
            claim = None
        if _SLOT.search(text):
            flag("unfilled_placeholder", block)
        if _DRAFT.search(text):
            flag("draft_marker", block)
        if style.startswith(("Heading", "TOC")) or style in {"Title", "Subtitle", "PrismContents"}:
            continue
        if element._element.xpath(".//w:drawing"):
            has_body = True
        if not table and element.runs and all(r.font.name == "Consolas" for r in element.runs):
            has_body |= bool(text)
            continue
        if _CODE.match(text):
            flag("possible_markdown_residue", block)
        clean = _DRAFT.sub("", _SLOT.sub("", text)).strip()
        if not clean:
            continue
        has_body = True
        source |= bool(_SOURCE.search(clean))
        if claim is None and _CLAIM.search(clean):
            claim = block
        if not table:
            key = "".join(clean.split()).casefold()
            if len(key) >= 40:
                if key in seen:
                    flag("repeated_paragraph", block, first_block=seen[key])
                else:
                    seen[key] = block
    finish()
    return {
        "chapter_count": chapter,
        "chapters_with_body": completed,
        "body_coverage_percent": round(100 * completed / chapter, 1) if chapter else None,
        "issue_counts": dict(counts),
        "findings": findings,
        "truncated": sum(counts.values()) > len(findings),
    }
