"""Bounded editorial signals. These checks never infer whether claims are true."""

import re
from collections import Counter

from docx.table import Table

_SLOT = re.compile(r"\{\{[^{}\n]{1,100}\}\}")
_DRAFT = re.compile(r"待补充|待填写|待完善|待确认|\b(?:TODO|TBD|FIXME)\b", re.I)
_SOURCE = re.compile(r"来源|出处|参考文献|引自|https?://|\[\d{1,4}\]|\b(?:source|doi|references?)\b", re.I)
_CLAIM = re.compile(r"\d[\d,.]*\s*(?:%|％|万元|亿元|百分点|\bpercent\b)", re.I)
_CODE = re.compile(r"^(?:#{1,6}\s+|[|]\s*:?-{3,}:?\s*[|])")


def illustrations(doc):
    """Suggest tool arguments only for unambiguous, single-series tables."""
    result = []
    for block, item in enumerate(doc.iter_inner_content(), 1):
        if len(result) >= 12:
            break
        if not isinstance(item, Table):
            if (
                item.style
                and item.style.style_id.startswith("Heading")
                and re.search(r"流程|架构|工序|workflow|architecture", item.text, re.I)
            ):
                result.append(
                    {"block": block, "tool": "word.picture", "needs_asset": True, "topic": item.text[:100]}
                )
            continue
        if (
            len(item.columns) != 2
            or not 3 <= len(item.rows) <= 101
            or item._tbl.xpath(".//w:gridSpan | .//w:vMerge | .//w:tbl | .//w:ins | .//w:del | .//w:fldChar")
        ):
            continue
        rows = [[c.text.strip() for c in row.cells] for row in item.rows]
        if any(len(row) != 2 or not all(row) for row in rows):
            continue
        title = rows[0][1]
        labels = [r[0] for r in rows[1:]]
        raw = [r[1] for r in rows[1:]]
        if len(set(labels)) != len(labels) or any(re.search(r"合计|总计|^total$", s, re.I) for s in labels):
            continue
        if not re.search(r"[^\d.%％+\-]", title) or any(len(s) > 100 for s in [title, *labels]):
            continue
        if not all(re.fullmatch(r"-?\d{1,12}(?:\.\d{1,6})?[%％]?", v) for v in raw):
            continue
        percent = [v.endswith(("%", "％")) for v in raw]
        if any(percent) != all(percent):
            continue
        values = [float(v.rstrip("%％")) for v in raw]
        if all(percent) and not re.search("[%％]", title):
            title += " (%)"
        trend = all(re.fullmatch(r"(?:\d{4}年?|\d{1,2}月|Q[1-4]|\d{4}-\d{2})", s, re.I) for s in labels)
        result.append(
            {
                "block": block,
                "tool": "word.line_chart" if trend else "word.add_chart",
                "title": title,
                "labels": labels,
                "amounts": values,
            }
        )
    return result


def layout_points(scan):
    pages = max(1, scan.get("page_count", 1))
    return max(0, 35 - max(5 * scan["flagged_pages"], round(35 * scan["flagged_pages"] / pages)))


def quality_score(review, scan):
    """Observable editorial and rendered signals only. Never certify factual accuracy."""
    issues = review["issue_counts"]
    completeness = (
        0
        if not review["has_content"]
        else max(
            0,
            35
            - 12 * issues.get("empty_chapter", 0)
            - 8 * issues.get("unfilled_placeholder", 0)
            - 5 * issues.get("draft_marker", 0),
        )
    )
    editing = max(0, 20 - 5 * issues.get("repeated_paragraph", 0) - 4 * issues.get("possible_markdown_residue", 0))
    sourcing = max(0, 10 - 5 * issues.get("check_numeric_source", 0))
    layout = layout_points(scan)
    parts = {"completeness": completeness, "editing": editing, "source_signals": sourcing, "layout": layout}
    return {
        "score": sum(parts.values()) if review["has_content"] else 0,
        "components": parts if review["has_content"] else dict.fromkeys(parts, 0),
        "needs_review": bool(issues or scan["flagged_pages"] or not review["has_content"] or scan["truncated"]),
    }


def review_document(doc):
    counts = Counter()
    findings = []
    seen = {}
    chapter = block = completed = 0
    has_body = False
    any_content = False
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
            any_content = True
        if not table and element.runs and all(r.font.name == "Consolas" for r in element.runs):
            has_body |= bool(text)
            any_content |= bool(text)
            continue
        if _CODE.match(text):
            flag("possible_markdown_residue", block)
        clean = _DRAFT.sub("", _SLOT.sub("", text)).strip()
        if not clean:
            continue
        has_body = True
        any_content = True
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
        "has_content": any_content,
        "chapters_with_body": completed,
        "body_coverage_percent": round(100 * completed / chapter, 1) if chapter else None,
        "issue_counts": dict(counts),
        "findings": findings,
        "truncated": sum(counts.values()) > len(findings),
    }
