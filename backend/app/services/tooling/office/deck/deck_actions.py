"""Plan, render and modify presentations using authorized inputs only."""

from __future__ import annotations

import io
import math
from datetime import date
from pathlib import Path

import pymupdf
from openpyxl import load_workbook
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from prism_tools.engines.advanced import advanced_office
from prism_tools.engines.deck import slide_design
from prism_tools.engines.local import local_office

from app.services.tooling.office.deck import deck_catalog as catalog
from app.services.tooling.office.deck import (
    deck_composition,
    deck_direction,
    deck_intelligence,
    deck_ir,
    deck_planner,
    deck_review,
    deck_standards,
    deck_visuals,
)
from app.services.tooling.office.deck import deck_design as design
from app.services.tooling.office.deck.deck_preview import preview_copy


def _plan(args):
    en = args.get("language") == "en"
    topic = args["topic"]
    audience = args.get("audience", "Team" if en else "团队成员")
    occasion = args.get("occasion", "Briefing" if en else "汇报")
    minutes = args.get("minutes", 5)
    arc, sections = deck_intelligence.story_arc(args)
    theme = args.get("theme") or deck_planner.theme_for(f"{occasion} {audience} {topic}")
    theme, direction = deck_direction.guidance(args, theme)
    points = args.get("points") or sections
    titles = [topic, *points, "Next steps" if en else "行动清单"]
    weights = [
        1,
        *[
            5
            if title
            in ("操作示范", "动手练习", "Demonstration", "Guided practice", "产品演示", "Product demo", "场景演示")
            else 3
            for title in points
        ],
        2,
    ]
    slides = []
    elapsed = 0
    for i, title in enumerate(titles):
        end = round(60 * minutes * sum(weights[: i + 1]) / sum(weights))
        if not i:
            brief = f"{occasion} · {audience}"
            prompt = (
                f"Explain why {topic} matters to {audience}."
                if en
                else f"说明{topic}与{audience}的关系和本次目标。"
            )
        elif i == len(titles) - 1:
            brief = "Action, owner and deadline" if en else "列出下一步、责任人和时间。"
            prompt = "Confirm decisions and open questions." if en else "确认需要听众决定的事项及待核实信息。"
        else:
            brief = f"{topic} · {title}"
            prompt = (
                f"Explain {title} with one verified example for {audience}."
                if en
                else f"围绕{title}给{audience}讲一个已核实的例子，说明结论及依据。"
            )
        slides.append(
            {
                "page": i + 1,
                "title": title[:256],
                "text": brief,
                "notes": prompt,
                "seconds": end - elapsed,
                "image_brief": (
                    f"Illustrate {topic} — {title}, {theme} palette, {direction['imagery']}, "
                    "centered subject, no lettering, portrait crop"
                    if en
                    else f"围绕{topic}表现{title}，{direction['imagery']}，{theme}配色，"
                    "主体居中，竖幅，无文字、商标或水印"
                )[:900],
            }
        )
        elapsed = end
    planned = deck_planner.plan({**args, "slides": slides, "theme": theme}, outline=True)
    slides = planned["slides"]
    return {
        "design_plan": {**planned["visual_plan"], "title_pt": 34, "body_pt": direction["body_pt"]},
        "topic": topic,
        "narrative": arc,
        "image_jobs": deck_intelligence.image_jobs(slides, direction),
        "audience": audience,
        "occasion": occasion,
        "seconds": minutes * 60,
        "slides": slides,
        "questions": [f"What evidence supports {points[0]}?", f"What is the first risk for {audience}?"]
        if en
        else [f"有哪些证据可以支持“{points[0]}”？", f"{audience}开始执行时最需要防范什么风险？"],
    }


def redesign_text(deck, slide, options):
    """Recompose only explicitly selected text slides, keeping slide identity and notes."""
    title = slide.shapes.title
    if (
        title is None
        or not options.get("text")
        or any(key in options for key in ("layout", "replacements", "bilingual", "move_to"))
    ):
        raise ValueError
    if any(
        not shape.has_text_frame or shape.shape_type not in (MSO_SHAPE_TYPE.TEXT_BOX, MSO_SHAPE_TYPE.PLACEHOLDER)
        for shape in slide.shapes
    ):
        raise ValueError
    placeholder = slide.slide_layout.placeholders.get(1)
    if placeholder is None:
        raise ValueError
    for shape in list(slide.shapes):
        if shape.shape_id != title.shape_id:
            shape._element.getparent().remove(shape._element)
    slide.shapes.clone_placeholder(placeholder)
    spec = {
        "title": options.get("title", title.text),
        "text": options["text"],
        "condense": False,
        "design": options["redesign"],
    }
    if len(deck_composition._sections(spec)) > 6:
        raise ValueError
    deck_composition.compose(
        deck, slide, spec, options["page"] - 1, len(deck.slides), options.get("theme", "business")
    )
    if "notes" in options:
        slide.notes_slide.notes_text_frame.text = options["notes"]


def _file(path, read, ext):
    if Path(path).suffix.lower() != "." + ext:
        raise ValueError
    data = read(path)
    if not 0 < len(data) <= 16 * 1024**2:
        raise ValueError
    return data


def _deck(data):
    deck = Presentation(local_office._source(data))
    if not 1 <= len(deck.slides) <= 100:
        raise ValueError
    return deck


def _excel(args, read):
    data = _file(args["path"], read, "xlsx")
    book = load_workbook(local_office._source(data), read_only=True, data_only=True, keep_links=False)
    try:
        sheet = book[args["sheet"]] if "sheet" in args else book.active
        if not 2 <= sheet.max_column <= 9 or not 2 <= sheet.max_row <= 201:
            raise ValueError
        header, *rows = sheet.iter_rows(values_only=True)
        title = args.get("title", sheet.title)
    finally:
        book.close()
    series = []
    if any(r[0] is None for r in rows) or any(v is None for v in header[1:]):
        raise ValueError
    categories = [str(row[0])[:120] for row in rows]
    for j, label in enumerate(header[1:], 1):
        values = [r[j] for r in rows]
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in values):
            raise ValueError
        series.append({"name": str(label)[:120], "values": values})
    kind = args.get("kind", "auto")
    if kind == "auto":
        kind = "line" if isinstance(rows[0][0], date) else "bar" if len(rows) > 6 else "column"
    if kind == "bubble":
        if len(series) != 2:
            raise ValueError
        series[0]["sizes"] = series.pop()["values"]
    if "baseline" in args:
        deck = _deck(_file(args["baseline"], read, "pptx"))
    else:
        deck = Presentation()
        deck.slide_width = 12192000
    slide = design.new_slide(deck, {**args, "title": title})
    deck_visuals._chart(
        deck,
        slide,
        {"kind": kind, "categories": categories, "series": series},
        args.get("theme", "business"),
        brand=args,
        box=(0.07, 0.22, 0.86, 0.70),
    )
    if kind != "waterfall":
        slide.shapes[-1].chart.has_legend = len(series) > 1 or kind in ("pie", "doughnut")
    return local_office._save(deck, "pptx")


def _sheet(sources, lock, *, pdf_bytes=None):
    columns = min(2, sum(len(nums) for _, nums in sources))
    width = 900
    result = Image.new(
        "RGB", (columns * width, 560 * math.ceil(sum(len(nums) for _, nums in sources) / columns)), "#F0F3F7"
    )
    draw = ImageDraw.Draw(result)
    index = 0
    for body, nums in sources:
        pdf = pdf_bytes if pdf_bytes is not None else advanced_office._office_pdf(".pptx", preview_copy(body))[1]
        with lock, pymupdf.open(stream=pdf, filetype="pdf") as doc:
            for num in nums:
                page = doc[num - 1]
                factor = min(874 / page.rect.width, 514 / page.rect.height)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(factor, factor), alpha=False)
                x, y = index % columns * width, index // columns * 560
                label = ("BEFORE" if not index else "AFTER") if len(sources) > 1 else "PAGE"
                draw.text((x + 14, y + 7), f"{label}  {num}", fill="#132F4E")
                result.paste(
                    Image.frombytes("RGB", (pix.width, pix.height), pix.samples),
                    (x + (width - pix.width) // 2, y + 30),
                )
                index += 1
    buffer = io.BytesIO()
    result.save(buffer, "PNG")
    return "png", buffer.getvalue()


def run_design(name, args, read, lock, inspect):
    if name == "ppt.template_list":
        return {
            "scenarios": {k: {"style": s, "theme": t, "density": d} for k, (s, t, d) in deck_ir.TEMPLATES.items()},
            "slide_types": list(deck_ir.TYPES),
            "standards": deck_standards.describe({}),
            "themes": {k: v.split() for k, v in catalog.THEMES.items()},
            "styles": {
                k: {"theme": v[0], "imagery": v[1], "body_pt": v[3]} for k, v in deck_direction.STYLES.items()
            },
            "layouts": catalog.LAYOUTS,
            "designs": deck_composition.DESIGNS,
            "visuals": {
                "diagram": deck_visuals.DIAGRAMS,
                "chart": ["auto", *deck_visuals.CHARTS],
                "icons": list(deck_visuals.ICONS),
            },
        }
    if name in {"ppt.plan", "ppt.storyboard"}:
        plan = _plan(args)
        if name == "ppt.plan":
            plan["outline"] = [
                {"page": s["page"], "title": s["title"], "seconds": s["seconds"]} for s in plan.pop("slides")
            ]
        return plan
    if name == "ppt.chart_from_excel":
        return _excel(args, read)
    if name == "ppt.compare":
        before = args.get("page", 1)
        sources = []
        for path, num in zip(args["paths"], (before, args.get("after_page", before)), strict=True):
            body = _file(path, read, "pptx")
            if num > len(_deck(body).slides):
                raise ValueError
            sources.append((body, [num]))
        return _sheet(sources, lock)
    body = _file(args["path"], read, "pptx")
    deck = _deck(body)
    count = len(deck.slides)
    pages = args.get("pages", list(range(1, count + 1)))
    if any(n < 1 or n > count for n in pages) or args.get("page", 1) > count:
        raise ValueError
    if name == "ppt.ai_review":
        return (*_sheet([(body, pages[:6])], lock), deck_review.review_request(body, pages[:6], count))
    if name == "ppt.finalize":
        report = inspect(name, deck, body, args)
        deck_review.final_gate(report, body, args)
        if not report["passed"]:
            return report
        return "pptx", body, report
    if name == "ppt.extract_theme":
        extracted = design.extract(deck)
        profile = {"palette": extracted["palette"]}
        fonts = [font for font in extracted["fonts"] if 0 < len(font) <= 64 and not font.startswith("+")]
        if fonts:
            profile["font"] = fonts[0]
        return {**extracted, "suggested_profile": profile}
    if name == "ppt.resize":
        design.resize(deck, args["aspect_ratio"])
    elif name in {"ppt.diagram", "ppt.infographic"}:
        design.diagram(deck, args)
    elif name == "ppt.illustrate":
        key = args["picture"]
        if Path(key).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise ValueError
        design.illustrate(deck, deck.slides[args["page"] - 1], read(key), args.get("fit", "cover"))
    elif name == "ppt.regenerate_slide":
        if "edits" in args:
            edits = args["edits"]
            if any(not 1 <= e["page"] <= count for e in edits):
                raise ValueError
            if len({e["page"] for e in edits}) != len(edits) or "move_to" in args:
                raise ValueError
        else:
            edits = [args]
        for edit in edits:
            options = {**args, **edit}
            operation = redesign_text if options.get("redesign") else design.regenerate
            operation(deck, deck.slides[edit["page"] - 1], options)
    elif name in {"ppt.apply_theme", "ppt.beautify"}:
        logo = None
        if "baseline" in args:
            brand = _deck(_file(args["baseline"], read, "pptx"))
            spec = design.extract(brand)
            args = dict(args)
            if "theme" not in args:
                args.setdefault("palette", spec["palette"])
            if spec["fonts"]:
                args.setdefault("font", spec["fonts"][0])
            if "logo_sha256" in args:
                logo = design.logo_bytes(brand, args["logo_sha256"])
        elif "logo_sha256" in args:
            raise ValueError
        for n in pages:
            slide = deck.slides[n - 1]
            beautify = name == "ppt.beautify"
            if beautify:
                design.position(deck, slide, args.get("layout", "cover-standard" if n == 1 else "report-standard"))
                slide_design.arrange(deck, slide)
            design.style(slide, args, beautify)
            design.brand_marks(deck, slide, args, logo)
    else:
        raise ValueError
    return local_office._save(deck, "pptx")
