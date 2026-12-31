"""Report checkpoints are ordinary DOCX artifacts, independent of worker lifetime."""

import re
from collections import Counter, defaultdict
from copy import deepcopy

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.part import Part
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm
from docx.table import Table

from prism_tools.engines.local import local_office, word_blocks
from prism_tools.engines.pro import word_front, word_quality, word_review

TEMPLATES = {
    "official": ("default", "仿宋", 16, ("主送单位", "事项与依据", "执行要求", "落款与日期")),
    "technical": ("blue", "微软雅黑", 11, ("目标与约束", "总体架构", "接口与数据", "实施计划", "风险与验收")),
    "bid": ("dark", "宋体", 12, ("投标函", "资质与业绩", "需求响应", "实施与服务", "报价明细", "偏离说明")),
    "contract": (
        "default",
        "宋体",
        12,
        ("合同主体", "标的与范围", "价款与支付", "交付与验收", "违约与争议解决", "签署"),
    ),
    "research": ("green", "宋体", 11, ("摘要", "研究问题", "数据与方法", "研究结果", "局限与建议", "参考文献")),
}
_SLOT = re.compile(r"\{\{chapter_(\d+)\}\}")
_METRIC = re.compile(r"^([^:：\n]{1,40})[:：]\s*([-+]?\d[\d,.]*\s*(?:%|万元|元|人|件|天|台|次)?)$")


_PENDING_STYLE = "PrismPendingChapter"


def _pending(paragraph, index):
    return paragraph.text == f"{{{{chapter_{index}}}}}" or (
        paragraph.text == "待填写" and paragraph.style and paragraph.style.name == _PENDING_STYLE
    )


def _progress(chapters):
    pending = [
        i
        for i, (_, lines) in enumerate(chapters, 1)
        if not lines or any(_pending(p, i) or _SLOT.fullmatch(p.text) for p in lines)
    ]
    return {
        "chapter_count": len(chapters),
        "pending": pending,
        "next_number": pending[0] if pending else (len(chapters) + 1 if len(chapters) < 500 else None),
        "delivery_status": "incomplete" if pending else "review",
        "next_tool": "word.write_chapter" if pending else "word.report_status",
    }


def _create(args):
    theme, font, size, headings = TEMPLATES[args["report_type"]]
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    word_quality.apply_theme(doc, {"theme": theme, "family": font, "points": size, "margin": 25})
    word_blocks.prepare_generated_styles(doc)
    title = doc.add_heading(args["title"], level=0)
    word_front.report_cover(doc, title, args["report_type"])
    marker = doc.styles.add_style(_PENDING_STYLE, WD_STYLE_TYPE.PARAGRAPH)
    marker.base_style = doc.styles["Normal"]
    marker.font.italic = True
    for heading in headings:
        doc.add_heading(heading, level=1)
        doc.add_paragraph("待填写", style=marker)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    section.footer.paragraphs[0]._p.append(field)
    word_front.refresh_contents(doc)
    return doc


def _chapters(doc):
    chapters = []
    for p in doc.iter_inner_content():
        if isinstance(p, Table):
            if chapters:
                chapters[-1][1].extend(para for row in p.rows for cell in row.cells for para in cell.paragraphs)
            continue
        if p.style and p.style.style_id == "Heading1":
            chapters.append((p, []))
        elif chapters:
            chapters[-1][1].append(p)
    return chapters


def _write(doc, args):
    chapters = _chapters(doc)
    index = args["chapter_number"]
    title, body = args["chapter_title"].strip(), args["chapter_body"].strip()
    if not title or not body or _SLOT.search(body) or not 1 <= index <= min(500, len(chapters) + 1):
        raise ValueError
    if index <= len(chapters):
        heading, contents = chapters[index - 1]
        if len(contents) != 1 or not _pending(contents[0], index):
            raise ValueError
        heading.text = title
        anchor = contents[0]
    else:
        doc.add_heading(title, level=1)
        anchor = doc.add_paragraph()
    word_blocks.write_blocks(doc, body, anchor=anchor)
    anchor._p.getparent().remove(anchor._p)
    word_front.refresh_contents(doc)


def _status(doc):
    chapters = _chapters(doc)
    names = [p.text.strip() for p, _ in chapters]
    pending = _progress(chapters)["pending"]
    metrics = defaultdict(dict)
    for i, (_, lines) in enumerate(chapters, 1):
        for p in lines:
            if match := _METRIC.fullmatch(p.text.strip()):
                metrics[match[1].strip()].setdefault(match[2].strip(), i)
    gaps = []
    last = 0
    for p in doc.paragraphs:
        if p.style and (m := re.fullmatch(r"Heading([1-9])", p.style.style_id)):
            level = int(m[1])
            if level > last + 1:
                gaps.append(p.text[:100])
            last = level
    next_number = pending[0] if pending else len(names) + 1
    prior = chapters[next_number - 2][1] if next_number > 1 else []
    return {
        "chapter_count": len(names),
        "content_review": word_review.review_document(doc),
        "illustration_plan": word_review.illustrations(doc),
        "titles": [name[:100] for name in names[:500]],
        "pending": pending,
        "next_number": next_number if next_number <= 500 else None,
        "previous_tail": "\n".join(p.text for p in prior[-3:])[-500:],
        "duplicate_titles": [name[:100] for name, n in Counter(names).items() if n > 1][:50],
        "heading_gaps": gaps[:50],
        "metric_conflicts": [
            {"label": key, "values_by_first_chapter": dict(list(values.items())[:10])}
            for key, values in metrics.items()
            if len(values) > 1
        ][:50],
        "placeholders": sorted(
            set(re.findall(r"\{\{([^{}]{1,100})\}\}", "\n".join(p.text for p in doc.paragraphs)))
        )[:100],
    }


def _learn_direct_styles(doc, reference):
    # A single emphasized word should not dictate the font of an entire report.
    samples = defaultdict(Counter)
    for paragraph in reference.paragraphs:
        if not paragraph.style or paragraph.style.name not in doc.styles:
            continue
        name = paragraph.style.name
        if name not in {"Normal", "Body Text", "Title", "Subtitle"} and not name.startswith("Heading "):
            continue
        for element, tags, weight in [
            (paragraph._p.pPr, ("spacing", "ind", "jc"), 1),
            *((r._r.rPr, ("rFonts", "sz", "color"), len(r.text)) for r in paragraph.runs if r.text.strip()),
        ]:
            for tag in tags:
                prop = element.find(qn("w:" + tag)) if element is not None else None
                attrs = tuple(sorted(prop.attrib.items())) if prop is not None else ()
                samples[name, tag][attrs] += weight
    for (name, tag), choices in samples.items():
        attrs, votes = choices.most_common(1)[0]
        if not attrs or votes * 2 <= choices.total():
            continue
        style = doc.styles[name].element
        parent = style.get_or_add_pPr() if tag in ("spacing", "ind", "jc") else style.get_or_add_rPr()
        prop = getattr(parent, "get_or_add_" + tag)()
        prop.attrib.clear()
        prop.attrib.update(dict(attrs))


def _reference(doc, reference):
    # Import formatting only. Numbering, section properties and relationships refer to the source package.
    applied = []
    for style in reference.styles:
        if style.type != WD_STYLE_TYPE.PARAGRAPH:
            continue
        level = style.element.find("./" + qn("w:pPr") + "/" + qn("w:outlineLvl"))
        name = style.name
        if name not in {"Normal", "Body Text", "Title", "Subtitle", *(f"Heading {n}" for n in range(1, 10))}:
            if level is None or not re.fullmatch("[0-8]", level.get(qn("w:val"), "")):
                continue
            name = f"Heading {int(level.get(qn('w:val'))) + 1}"
        target = doc.styles[name] if name in doc.styles else doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        for tag in ("w:pPr", "w:rPr"):
            source = style.element.find(qn(tag))
            if source is None:
                continue
            props = deepcopy(source)
            for unsafe in ("w:numPr", "w:sectPr", "w:pPrChange", "w:rPrChange"):
                for element in list(props.iter(qn(unsafe))):
                    element.getparent().remove(element)
            old = target.element.find(qn(tag))
            if old is not None:
                target.element.replace(old, props)
            elif tag == "w:pPr" and target.element.find(qn("w:rPr")) is not None:
                target.element.find(qn("w:rPr")).addprevious(props)
            else:
                target.element.append(props)
        applied.append(name)
    # Only copy an internal theme, never the reference document, headers, or embedded objects.
    source = next((r for r in reference.part.rels.values() if r.reltype == RT.THEME and not r.is_external), None)
    target = next((r for r in doc.part.rels.values() if r.reltype == RT.THEME and not r.is_external), None)
    if (
        source
        and target
        and not source.target_part.rels
        and source.target_part.content_type == target.target_part.content_type
    ):
        theme = Part(
            target.target_part.partname, target.target_part.content_type, source.target_part.blob, doc.part.package
        )
        doc.part.drop_rel(target.rId)
        doc.part.relate_to(theme, RT.THEME)
    _learn_direct_styles(doc, reference)
    return applied


def _no_regression(before, after):
    prior = Counter(issue for row in before["findings"] for issue in row["issues"])
    current = Counter(issue for row in after["findings"] for issue in row["issues"])
    return (
        after["flagged_pages"] <= before["flagged_pages"]
        and word_review.layout_points(after) >= word_review.layout_points(before)
        and after.get("page_count", 0)
        <= before.get("page_count", 0) + (before["flagged_pages"] - after["flagged_pages"])
        and current <= prior
        and not after["truncated"]
        and not before["truncated"]
    )


def _fit_tall_images(doc):
    heights = [
        s.page_height - s.top_margin - s.bottom_margin
        for s in doc.sections
        if s.page_height and s.top_margin is not None and s.bottom_margin is not None
    ]
    # Reserve space for the paragraph line box and an accompanying caption.
    height = min(heights, default=0) - Mm(16)
    count = 0
    if height > 0:
        for shape in doc.inline_shapes:
            if shape.height > height:
                shape.width = max(1, round(shape.width * height / shape.height))
                shape.height = height
                count += 1
    return count


def _finalize(doc, original):
    review = word_review.review_document(doc)
    before = word_quality.publish("layout_check", {}, original)
    changes = Counter()
    for p in doc.paragraphs:
        if (
            p.style
            and p.style.style_id in {"Normal", "BodyText"}
            and len(p.text) >= 80
            and p.paragraph_format.widow_control is None
        ):
            p.paragraph_format.widow_control = True
            changes["widow_control"] += 1
        if p.style and p.style.style_id.startswith("Heading"):
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.keep_together = True
            changes["headings"] += 1
        elif p.style and p.style.style_id == "Caption" and p._p.getprevious() is not None:
            previous = p._p.getprevious()
            if previous.tag == qn("w:p") and previous.xpath(".//w:drawing"):
                previous.get_or_add_pPr().get_or_add_keepNext().val = True
                p.paragraph_format.keep_together = True
                changes["captions"] += 1
    widths = [
        s.page_width - s.left_margin - s.right_margin
        for s in doc.sections
        if s.page_width and s.left_margin is not None and s.right_margin is not None
    ]
    width = min(widths, default=0)
    if width > 0:
        for shape in doc.inline_shapes:
            if shape.width > width:
                shape.height = round(shape.height * width / shape.width)
                shape.width = width
                changes["images"] += 1
        for table in doc.tables:
            sizes = [col.width or 0 for col in table.columns]
            total = sum(sizes)
            if total > width and all(sizes) and not table._tbl.xpath(".//w:gridSpan | .//w:vMerge"):
                for col, size in zip(table.columns, sizes, strict=True):
                    col.width = round(size * width / total)
                    for cell in col.cells:
                        cell.width = col.width
                changes["tables"] += 1
    _, candidate = local_office._save(doc, "docx")
    Document(local_office._source(candidate))
    after = word_quality.publish("layout_check", {}, candidate)
    accepted = _no_regression(before, after)
    rounds = [{"pass": "layout", "accepted": accepted, "flagged_pages": after["flagged_pages"]}]
    best = candidate if accepted else original
    scan = after if accepted else before
    if not accepted:
        doc = Document(local_office._source(original))
    resized = _fit_tall_images(doc)
    if resized and not scan["truncated"]:
        changes["tall_images"] = resized
        _, adjusted = local_office._save(doc, "docx")
        checked = word_quality.publish("layout_check", {}, adjusted)
        keep = _no_regression(scan, checked) and checked["page_count"] <= scan["page_count"]
        rounds.append({"pass": "image_height", "accepted": keep, "flagged_pages": checked["flagged_pages"]})
        if keep:
            best, scan, after, accepted = adjusted, checked, checked, True
    return (
        "docx",
        best,
        {
            "before": before,
            "after": after,
            "accepted": accepted,
            "attempted": dict(changes),
            "rounds": rounds,
            "delivered": scan,
            "quality_before": word_review.quality_score(review, before),
            "quality_delivered": word_review.quality_score(review, scan),
            **_progress(_chapters(doc)),
            "content_review": review,
        },
    )


def process(op, args, data):
    if op == "create_report":
        template = _create(args)
        return (*local_office._save(template, "docx"), _progress(_chapters(template)))
    doc = Document(local_office._source(data[0]))
    if op == "report_status":
        return _status(doc)
    if op == "finalize":
        return _finalize(doc, data[0])
    if op == "reference_style":
        applied = _reference(doc, Document(local_office._source(data[1])))
        return (*local_office._save(doc, "docx"), {"styles": applied})
    if op != "write_chapter":
        raise ValueError
    _write(doc, args)
    return (*local_office._save(doc, "docx"), {"chapter": args["chapter_number"], **_progress(_chapters(doc))})
