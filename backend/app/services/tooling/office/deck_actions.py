"""Plan, render and modify presentations using authorized inputs only."""

from __future__ import annotations

import io
import math
import re
from datetime import date
from pathlib import Path

import pymupdf
from openpyxl import load_workbook
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from prism_tools.engines import advanced_office, local_office, slide_design

from app.services.tooling.office import deck_catalog as catalog
from app.services.tooling.office import deck_composition, deck_review, deck_visuals
from app.services.tooling.office import deck_design as design
from app.services.tooling.office.deck_preview import preview_copy


def _plan(args):
    en = args.get("language") == "en"
    topic = args["topic"]
    audience = args.get("audience", "Team" if en else "团队成员")
    occasion = args.get("occasion", "Briefing" if en else "汇报")
    minutes = args.get("minutes", 5)
    sections = (
        ["Context", "Evidence", "Options", "Recommendation", "Execution", "Risks", "Measurement"]
        if en
        else ["现状与问题", "事实与数据", "可选方案", "建议方案", "实施路径", "风险与应对", "效果衡量"]
    )
    theme = args.get("theme")
    if not theme:
        theme = next(
            (
                key
                for pattern, key in [
                    (r"学术|论文|academic|research", "academic"),
                    (r"技术|科技|技术分享|engineering|technical", "science"),
                    (r"年会|发布会|launch|keynote", "indigo"),
                    (r"培训|workshop|training", "forest"),
                    (r"管理层|经营|board|executive", "navy"),
                ]
                if re.search(pattern, f"{occasion} {audience}", re.I)
            ),
            "business",
        )
    points = args.get("points") or sections[: max(1, min(7, minutes - 1))]
    titles = [topic, *points, "Next steps" if en else "行动清单"]
    weights = [1, *([3] * len(points)), 2]
    slides = []
    elapsed = 0
    for i, title in enumerate(titles):
        end = round(60 * minutes * sum(weights[: i + 1]) / sum(weights))
        if not i:
            layout = "cover-standard"
            brief = f"{occasion} · {audience}"
            prompt = (
                f"Explain why {topic} matters to {audience}."
                if en
                else f"说明{topic}与{audience}的关系和本次目标。"
            )
        elif i == len(titles) - 1:
            layout = "summary-standard"
            brief = "Action, owner and deadline" if en else "列出下一步、责任人和时间。"
            prompt = "Confirm decisions and open questions." if en else "确认需要听众决定的事项及待核实信息。"
        else:
            layout = ("report-standard", "sidebar-inset", "feature-standard")[(i - 1) % 3]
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
                "layout": layout,
                "design": deck_composition.choose_design(title, i, len(titles)),
                "seconds": end - elapsed,
                "image_brief": (
                    f"Illustrate {title}, {theme} palette, centered subject, no lettering, portrait crop"
                    if en
                    else f"以{title}为主题的编辑插画，{theme}配色，主体居中，竖幅，无文字、商标或水印"
                )[:900],
            }
        )
        elapsed = end
    return {
        "design_plan": {
            "theme": theme,
            "palette": catalog.THEMES[theme].split(),
            "aspect_ratio": "16:9",
            "font": "Microsoft YaHei",
            "title_pt": 34,
            "body_pt": 21,
            "sequence": [s["design"] for s in slides],
        },
        "topic": topic,
        "audience": audience,
        "occasion": occasion,
        "seconds": minutes * 60,
        "slides": slides,
        "questions": [f"What evidence supports {points[0]}?", f"What is the first risk for {audience}?"]
        if en
        else [f"有哪些证据可以支持“{points[0]}”？", f"{audience}开始执行时最需要防范什么风险？"],
    }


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
    chart = CategoryChartData()
    if any(r[0] is None for r in rows) or any(v is None for v in header[1:]):
        raise ValueError
    chart.categories = [str(row[0])[:120] for row in rows]
    for j, label in enumerate(header[1:], 1):
        values = [r[j] for r in rows]
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in values):
            raise ValueError
        chart.add_series(str(label)[:120], values)
    kind = args.get("kind", "auto")
    if kind == "auto":
        kind = "line" if isinstance(rows[0][0], date) else "bar" if len(rows) > 6 else "column"
    if kind == "pie" and (len(header) != 2 or min(values) < 0 or not sum(values)):
        raise ValueError
    chart_type = {
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "pie": XL_CHART_TYPE.PIE,
    }[kind]
    if "baseline" in args:
        deck = _deck(_file(args["baseline"], read, "pptx"))
    else:
        deck = Presentation()
        deck.slide_width = 12192000
    slide = design.new_slide(deck, {**args, "title": title})
    native = slide.shapes.add_chart(chart_type, *design.rect(deck, (0.07, 0.22, 0.86, 0.70)), chart).chart
    native.has_legend = len(header) > 2 or kind == "pie"
    native.font.color.rgb = design.palette(args)[1]
    return local_office._save(deck, "pptx")


def _sheet(sources, lock):
    columns = min(2, sum(len(nums) for _, nums in sources))
    width = 900
    result = Image.new(
        "RGB", (columns * width, 560 * math.ceil(sum(len(nums) for _, nums in sources) / columns)), "#F0F3F7"
    )
    draw = ImageDraw.Draw(result)
    index = 0
    for body, nums in sources:
        _, pdf = advanced_office._office_pdf(".pptx", preview_copy(body))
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
            "themes": {k: v.split() for k, v in catalog.THEMES.items()},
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
        return design.extract(deck)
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
            if len({e["page"] for e in edits}) != len(edits) or "move_to" in args:
                raise ValueError
            for edit in edits:
                design.regenerate(deck, deck.slides[edit["page"] - 1], {**args, **edit})
        else:
            design.regenerate(deck, deck.slides[args["page"] - 1], args)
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
