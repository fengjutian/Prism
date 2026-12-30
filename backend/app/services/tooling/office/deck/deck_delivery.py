"""Shared checks for generated decks and reopened PPTX files."""

import io
import re
import unicodedata
from datetime import date

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE

from app.services.tooling.office.deck import deck_intelligence

PASS_SCORE = 90
BATCH_SIZE = 6
_DIGITS = "零一二三四五六七八九"
_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
_COUNT = re.compile(
    r"(?<![0-9第每])(\d{1,2}|[两一二三四五六七八九十]{1,3})\s*(?:件事|步(?!行)|[个大项类条种]?(?:步骤|要点|建议|任务|措施|原则|方法|问题|目标|行动|风险|阶段|策略|原因|挑战|优势|重点|方案|事项))"
    r"|\b(\d{1,2}|"
    + "|".join(_WORDS)
    + r")\s+(?:steps|actions|tips|priorities|goals|risks|tasks|things|principles|reasons)\b",
    re.I,
)


def topic(body, fallback):
    deck = Presentation(io.BytesIO(body))
    if not len(deck.slides):
        return fallback
    slide = deck.slides[0]
    title = slide.shapes.title
    text = title.text if title is not None else ""
    if not text.strip():
        text = next((s.text for s in slide.shapes if s.has_text_frame and s.text.strip()), "")
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]+', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = re.sub(r"(?:\.pptx|_\d{4}-\d\d-\d\d_\d{4}(?:\d{2})?|_正式版|_草稿)+$", "", text, flags=re.I)
    return text[:48].rstrip(" .") or fallback


def delivery_label(stem, report):
    if re.search(r"(?:^|[ _-])(?:test|probe)(?:$|[ _-])|测试稿|测试版|测试$", stem, re.I):
        return "测试稿"
    if (
        report.get("passed") is True
        and report.get("delivery_status") == "ready"
        and not report.get("revision_pages")
        and not report.get("errors")
        and report.get("technical_passed") is not False
        and report.get("visual_passed") is not False
    ):
        return "正式版"
    return "草稿"


def batches(count):
    return [list(range(i, min(i + BATCH_SIZE, count + 1))) for i in range(1, count + 1, BATCH_SIZE)]


def number(token):
    token = token.lower().replace("两", "二")
    if token in _WORDS:
        return _WORDS.index(token)
    if token.isdecimal():
        return int(token)
    if token in _DIGITS and len(token) == 1:
        return _DIGITS.index(token)
    tens, _, units = token.partition("十")
    if "十" in token and len(tens) <= 1 and len(units) <= 1 and tens in _DIGITS and units in _DIGITS:
        return (number(tens) if tens else 1) * 10 + (number(units) if units else 0)
    return None


def consistency(slide):
    title = slide.shapes.title
    if title is None:
        return []
    heading = title.text.strip()
    if re.search(r"\(\d+/\d+\)$", heading):
        return []  # A continuation is only part of the list.
    shapes = [s for s in slide.shapes if s.has_text_frame and s.text.strip() and s.shape_id != title.shape_id]
    arrows = [
        s
        for s in shapes
        if s.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE
        and s.auto_shape_type in (MSO_SHAPE.RIGHT_ARROW, MSO_SHAPE.CHEVRON)
    ]
    labels = [s for s in shapes if s.name in {"Step", "Panel heading", "Section heading"}]
    lines = [line.strip() for s in shapes for line in s.text.splitlines() if line.strip()]
    issues = []
    for line in [heading, *lines]:
        for start, end in re.findall(
            r"(?<!\d)(\d{4}-\d\d-\d\d)\s*(?:至|到|~|–|→|\bto\b)\s*(\d{4}-\d\d-\d\d)(?!\d)", line, re.I
        ):
            try:
                if date.fromisoformat(start) > date.fromisoformat(end):
                    issues.append(["reversed_dates", start, end])
            except ValueError:
                issues.append(["invalid_dates", start, end])
    indices = [int(m[1]) for line in lines if (m := re.match(r"^(\d{1,2})[、.)）](?!\d)", line))]
    if len(indices) > 1 and len(indices) == len(lines) and indices != list(range(1, len(lines) + 1)):
        issues.append(["list_sequence", *indices])
    matches = list(_COUNT.finditer(heading))
    if len(matches) != 1 or any(s.name == "Subtitle" for s in shapes):
        return issues
    expected = number(matches[0][1] or matches[0][2])
    # One task can contain several steps. An explicit "one step" still counts.
    if expected == 1 and matches[0][0].endswith(("件事", "任务")):
        return issues
    actual = len(arrows or labels) or (len(lines) if len(shapes) == 1 and len(lines) > 1 else 0)
    if actual and expected is not None and actual != expected:
        issues.append(["item_count", expected, actual])
    return issues


def gate(report, count, *, require_visual=False):
    pages = report.get("pages", [])
    complete = report.get("rendered_pages") == count and [p["page"] for p in pages] == list(range(1, count + 1))
    technical = report.get("technical_passed", report.get("passed", False))
    pending = {p["page"] for p in pages if p["score"] < PASS_SCORE or p.get("content_issues")}
    pending.update(set(range(1, count + 1)) - {p["page"] for p in pages})
    pending.update(
        item["page"]
        for item in report.get("picture_audit", [])
        if {"blank", "distortion"}.intersection(item["issues"])
    )
    if require_visual:
        pending.update(report.get("needs_vision", []))
    score = deck_intelligence.score_deck(report) if complete else 0
    visual = report.get("visual_score")
    if visual is not None:
        score = min(score, visual)
    passed = bool(
        complete
        and technical
        and not pending
        and score >= PASS_SCORE
        and (not require_visual or report.get("visual_passed", False))
    )
    report.update(
        technical_passed=technical,
        quality_score=score,
        threshold=PASS_SCORE,
        passed=passed,
        delivery_status="ready" if passed else "draft",
        revision_pages=sorted(pending),
    )
