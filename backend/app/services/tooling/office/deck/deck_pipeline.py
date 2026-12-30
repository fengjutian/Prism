"""Batch authoring and bounded, rendered checks for desktop presentations."""

from __future__ import annotations

import io
import zipfile
from copy import deepcopy
from pathlib import Path
from threading import Lock

import pymupdf
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Pt
from prism_tools.deck_catalog import EXTRA_PIPELINE
from prism_tools.deck_catalog import TOOLS as CONTRACTS
from prism_tools.engines.advanced import advanced_office
from prism_tools.engines.deck import slide_design
from prism_tools.engines.local import local_office

from app.core.errors import AppError, ErrorCode
from app.services.tooling.core.work_progress import current
from app.services.tooling.office.deck import (
    deck_actions,
    deck_batches,
    deck_canvas,
    deck_catalog,
    deck_components,
    deck_composition,
    deck_delivery,
    deck_design,
    deck_intelligence,
    deck_optics,
    deck_ir,
    deck_planner,
    deck_professional,
    deck_review,
    deck_standards,
    deck_studio,
    deck_tables,
    deck_visuals,
)
from app.services.tooling.office.deck.deck_preview import preview_copy

TOOLS = {
    **deck_catalog.TOOLS,
    **{name: CONTRACTS[name] for name in EXTRA_PIPELINE},
}
_PAGE = {"type": "integer", "minimum": 1, "maximum": 100}
_THEMES = {key: value.split() for key, value in deck_catalog.THEMES.items()}
_RENDER_LOCK = Lock()


def schema_for(name, schema):
    if name in deck_catalog.TOOLS:
        configured = deck_catalog.configure(name, schema)
        if name in {"ppt.plan", "ppt.storyboard"}:
            configured["properties"]["brand"] = deck_studio.PROFILE
        if name == "ppt.finalize":
            configured["properties"].update(
                reference_text=deck_catalog.string(30000),
                require_vision={"type": "boolean"},
                reviews=deck_review.OPTIONS["reviews"],
                source_sha256=deck_review.OPTIONS["source_sha256"],
            )
        return configured
    schema = deepcopy(schema)
    props = schema["properties"]
    if name in {"ppt.create_deck", "ppt.create"}:
        props["slides"]["items"]["properties"]["notes"] = {"type": "string", "maxLength": 4000}
        if name == "ppt.create_deck":
            props.update(deck_studio.OPTIONS)
            props.update(deck_ir.OPTIONS)
            props["slides"]["items"]["properties"].update(deck_ir.FIELDS)
            presentation_options = {
                "polish": {"type": "boolean"},
                "transition": deck_catalog.choices("none", "fade", "wipe", "push"),
                "build": deck_catalog.choices("none", "auto", "appear"),
            }
            props.update(presentation_options)
            props["template_artifact_id"] = deck_studio.ASSET
            props["template_logo_sha256"] = {"type": "string", "pattern": "^[a-fA-F0-9]{64}$"}
            props["reference_text"] = deck_catalog.string(30000)
            props["theme"] = deck_catalog.THEME
            props["slides"]["items"]["properties"].update(
                **presentation_options,
                template_page=_PAGE,
                design={"type": "string", "enum": ["auto", *deck_composition.DESIGNS]},
                blocks=deck_composition.BLOCKS,
                elements=deck_studio.ELEMENTS,
                visual=deck_visuals.VISUAL,
                condense={"type": "boolean"},
                layout=deck_catalog.LAYOUT,
                page=_PAGE,
                seconds={"type": "integer", "minimum": 0, "maximum": 10800},
                image_brief=deck_catalog.string(900),
            )
    elif name == "ppt.batch_notes":
        props["notes"] = {
            "type": "array",
            "minItems": 1,
            "maxItems": 100,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["page", "text"],
                "properties": {"page": _PAGE, "text": {"type": "string", "maxLength": 4000}},
            },
        }
        schema["required"].append("notes")
    elif name in {"ppt.auto_layout", "ppt.auto_fix"}:
        props["pages"] = {"type": "array", "minItems": 1, "maxItems": 100, "uniqueItems": True, "items": _PAGE}
        if name == "ppt.auto_fix":
            props.update(deck_review.OPTIONS)
    elif name == "ppt.render":
        props["page"] = _PAGE
    elif name == "ppt.validate":
        props.update(
            reference_text=deck_catalog.string(30000),
            expected_pages=_PAGE,
            require_notes={"type": "boolean"},
            aspect_ratio={"type": "string", "enum": ["16:9", "4:3", "16:10"]},
        )
    return schema


def _style(deck, theme):
    background, ink, accent = (RGBColor.from_string(code) for code in _THEMES[theme])
    for number, slide in enumerate(deck.slides):
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = background
        for title, shape in ((True, slide.shapes.title), (False, slide.placeholders[1])):
            top, height = (
                ((0.22, 0.23) if title else (0.5, 0.39))
                if not number
                else ((0.07, 0.18) if title else (0.29, 0.64))
            )
            shape.left, shape.width = round(deck.slide_width * 0.075), round(deck.slide_width * 0.85)
            shape.top, shape.height = round(deck.slide_height * top), round(deck.slide_height * height)
            frame = shape.text_frame
            frame.word_wrap = True
            frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            for p in frame.paragraphs:
                p.font.size = Pt((36 if not number else 30) if title else 21)
                p.font.bold = title
                p.font.color.rgb = accent if title else ink
                p.space_after = Pt(8)


def _repair(deck, slide):
    slide_design.arrange(deck, slide)
    boxes = [
        s
        for s in slide.shapes
        if slide_design.kind(s) == "text" and not s.rotation and s.text.strip() and s.width and s.height
    ]
    placed = []
    for box in sorted(boxes, key=lambda s: s.top):
        box.width = min(box.width, deck.slide_width)
        box.height = min(box.height, deck.slide_height)
        box.left = max(0, min(box.left, deck.slide_width - box.width))
        box.top = max(0, min(box.top, deck.slide_height - box.height))
        box.text_frame.word_wrap = True
        box.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        for other in placed:
            if min(box.left + box.width, other.left + other.width) <= max(box.left, other.left):
                continue
            start = other.top + other.height + Pt(4)
            if box.top < start and start + box.height <= deck.slide_height:
                box.top = start
        placed.append(box)


def _fix(deck, pages):
    best = local_office._save(deck, "pptx")
    for _ in range(2):
        improved = False
        for n in pages:
            slide = deck.slides[n - 1]
            before = slide_design.analyze(deck, slide, n)["issues"]
            _repair(deck, slide)
            after = slide_design.analyze(deck, slide, n)["issues"]
            if _cost(after) > _cost(before):
                deck = Presentation(local_office._source(best[1]))
            else:
                best = local_office._save(deck, "pptx")
                improved |= _cost(after) < _cost(before)
        if not improved:
            break
    return best


def _cost(issues):
    weights = {
        "outside": 25,
        "overlap": 15,
        "balance": 3,
        "low_resolution": 5,
        "blank": 100,
        "clipped": 25,
        "small_text": 8,
        "missing_notes": 10,
        "missing_text": 25,
    }
    return sum(weights.get(issue[0], 0) for issue in issues)


def _rendered_issues(page, pix, slide):
    issues = []
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
    low, high = image.getextrema()
    if high - low < 8:
        issues.append(["blank"])
    spans = [
        s
        for b in page.get_text("dict", flags=0)["blocks"]
        for line in b.get("lines", [])
        for s in line["spans"]
        if s["text"].strip()
    ]
    if any(s["size"] < 10 for s in spans):
        issues.append(["small_text"])
    if any(not page.rect.contains(pymupdf.Rect(s["bbox"])) for s in spans):
        issues.append(["clipped"])
    text = "".join("".join(s["text"].split()) for s in spans)
    for shape in slide.shapes:
        if shape.has_text_frame:
            # LibreOffice inserts bullet glyphs between paragraphs.
            lines = ("".join(line.split()) for line in shape.text.splitlines())
            if any(line and line not in text for line in lines):
                issues.append(["missing_text", shape.shape_id])
    return issues


def _inspect(name, deck, body, args, *, pdf_bytes=None):
    count = len(deck.slides)
    target = args.get("page")
    if target and target > count:
        raise ValueError
    try:
        pdf = pdf_bytes if pdf_bytes is not None else advanced_office._office_pdf(".pptx", preview_copy(body))[1]
    except Exception as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "PPT 预览转换失败，请检查文件或 LibreOffice。", status_code=422
        ) from exc
    pages, errors = [], []
    output = io.BytesIO()
    if args.get("expected_pages", count) != count:
        errors.append("page_count")
    if "aspect_ratio" in args:
        x, y = map(int, args["aspect_ratio"].split(":"))
        if abs(deck.slide_width / deck.slide_height - x / y) > 0.002:
            errors.append("aspect_ratio")
    batches = [[target]] if target else deck_delivery.batches(count)
    with zipfile.ZipFile(output, "w") as archive:
        for batch in batches:
            # Release the shared PyMuPDF lock and page cache between batches.
            with _RENDER_LOCK, pymupdf.open(stream=pdf, filetype="pdf") as doc:
                if len(doc) != count:
                    raise ValueError
                for n in batch:
                    page = doc[n - 1]
                    scale = 1600 / max(page.rect.width, page.rect.height)
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                    if name == "ppt.render":
                        png = pix.tobytes("png")
                        if target:
                            return "png", png
                        archive.writestr(f"slide-{n:03}.png", png)
                        if output.tell() > 16 * 1024**2:
                            raise ValueError
                        continue
                    slide = deck.slides[n - 1]
                    analysis = slide_design.analyze(deck, slide, n)
                    issues = analysis["issues"] + _rendered_issues(page, pix, slide)
                    if args.get("require_notes") and not analysis["notes_excerpt"].strip():
                        issues.append(["missing_notes"])
                    content = deck_delivery.consistency(slide)
                    if work := current.get():
                        work.update("review", n, count)
                    pages.append(
                        {
                            "page": n,
                            "score": max(0, 100 - _cost(issues) - 20 * len(content)),
                            "issues": issues,
                            "content_issues": content,
                        }
                    )
    if name == "ppt.render":
        return "zip", output.getvalue()
    deck_intelligence.audit_deck(deck, pages, args.get("reference_text", ""))
    score = round(sum(p["score"] for p in pages) / len(pages), 1)
    passed = not errors and score >= deck_delivery.PASS_SCORE and not any(deck_review._issues(p) for p in pages)
    report = {
        "passed": passed,
        "score": score,
        "errors": errors,
        "pages": pages,
        "rendered_pages": len(pages),
        "review_batches": batches,
    }
    plain = [
        i
        for i, s in enumerate(deck.slides, 1)
        if len(s.shapes) == 2
        and s.shapes.title is not None
        and all(h.has_text_frame for h in s.shapes)
        and any(len(h.text.splitlines()) >= 2 for h in s.shapes)
    ]
    if count >= 3 and len(plain) * 2 >= count:
        report["design_warnings"] = [{"code": "repeated_title_body", "pages": plain}]
    pictures = deck_optics.audit(deck)
    if pictures:
        report["picture_audit"] = pictures
    deck_delivery.gate(report, count)
    return report


def structured_slides(args):
    if "visual_plan" in args:
        return args
    if any(set(s) & {"type", "table", "message", "data", "steps", "conclusion"} for s in args["slides"]):
        args = deck_studio.normalize_diagrams(args)
    args = deck_tables.paginate(deck_ir.prepare(args))
    prepared = deck_studio.paginate(_upgrade_outline(deck_professional.edit_copy(args)), adaptive=True)
    result = deck_planner.plan({**prepared, "auto_split": False})
    deck_ir.timing(result)
    result["visual_plan"]["standards"] = deck_standards.describe(result)
    result["visual_plan"]["seconds"] = [s.get("seconds") for s in result["slides"]]
    result["visual_plan"]["polished_input_pages"] = prepared.get("polished_pages", [])
    return result


def _upgrade_outline(args):
    """Upgrade whole legacy outlines but keep explicit single-slide positioning."""
    slides = args["slides"]
    if args.get("preserve_layout") or len(slides) < 3:
        return args
    if not all(
        "layout" in s and not any(k in s for k in ("design", "blocks", "visual", "elements")) for s in slides
    ):
        return args
    if not any(len(s["text"].splitlines()) >= 2 for s in slides[1:]):
        return args
    upgraded = []
    for i, s in enumerate(slides):
        slide = dict(s)
        slide.pop("layout")
        slide.setdefault("condense", False)
        if not i and len(s["text"].splitlines()) > 1:
            slide["design"] = "rows"
        upgraded.append(slide)
    return {**args, "slides": upgraded}


def run(name, args, read):
    if name in deck_catalog.TOOLS:
        return deck_actions.run_design(name, args, read, _RENDER_LOCK, _inspect)
    if name in {"ppt.create", "ppt.create_deck"}:
        if name == "ppt.create_deck":
            args = deck_studio.paginate(structured_slides(args))
        _, body = local_office.ppt("create", args, None)
        deck = Presentation(local_office._source(body))
        template = None
        if name == "ppt.create_deck":
            if "template" in args:
                template = deck_actions._deck(deck_actions._file(args["template"], read, "pptx"))
                args = deck_professional.deck_theme(deck, template, args)
            _style(deck, args.get("theme", "business"))

        def build(deck, slide, spec, index):
            if name == "ppt.create_deck" and ("table" in spec or spec.get("type") in deck_ir.COMPONENTS):
                renderer = deck_tables if "table" in spec else deck_components
                renderer.render(deck, slide, spec, args)
                if spec.get("notes"):
                    slide.notes_slide.notes_text_frame.text = spec["notes"]
                return
            if name == "ppt.create_deck" and "elements" in spec:
                notes = deck_canvas.canvas(deck, slide, spec, args, read)
                if notes:
                    slide.notes_slide.notes_text_frame.text = notes
                return
            if name == "ppt.create_deck" and "visual" in spec:
                if "blocks" in spec:
                    raise ValueError
                notes = deck_visuals.visual_slide(
                    deck, slide, spec, args.get("theme", "business"), read, args.get("brand")
                )
                if notes:
                    slide.notes_slide.notes_text_frame.text = notes
                return
            if name == "ppt.create_deck" and ("layout" not in spec or "design" in spec or "blocks" in spec):
                preferred = args.get("brand", {}).get("preferred_design")
                if preferred and index and spec.get("design", "auto") == "auto":
                    spec = {**spec, "design": preferred, "condense": False}
                notes = deck_composition.compose(
                    deck, slide, spec, index, len(deck.slides), args.get("theme", "business")
                )
                if notes:
                    slide.notes_slide.notes_text_frame.text = notes
                return
            if "layout" in spec:
                deck_design.position(deck, slide, spec["layout"])
            if "notes" in spec:
                slide.notes_slide.notes_text_frame.text = spec["notes"]

        if name == "ppt.create_deck":
            deck = deck_batches.generate(deck, args, build)
        else:
            if args.get("title"):
                deck.core_properties.title = args["title"]
            for index, (slide, spec) in enumerate(zip(deck.slides, args["slides"], strict=True)):
                build(deck, slide, spec, index)
        if name == "ppt.create_deck":
            for index, (slide, spec) in enumerate(zip(deck.slides, args["slides"], strict=True)):
                deck_standards.apply(deck, slide, spec, args, index)
                deck_visuals.finish_charts(slide, spec, args)
            deck_canvas.apply_brand(deck, args, read)
            if template is not None:
                deck_professional.apply_template(deck, template, args)
            deck_professional.animate_deck(deck, args)
        return local_office._save(deck, "pptx")
    if Path(args["path"]).suffix.lower() != ".pptx":
        raise ValueError
    body = read(args["path"])
    deck = Presentation(local_office._source(body))
    count = len(deck.slides)
    if not 1 <= count <= 100:
        raise ValueError
    if name == "ppt.batch_notes":
        seen = set()
        for item in args["notes"]:
            n = item["page"]
            if n in seen or not 1 <= n <= count:
                raise ValueError
            seen.add(n)
            deck.slides[n - 1].notes_slide.notes_text_frame.text = item["text"]
    elif name in {"ppt.auto_layout", "ppt.auto_fix"}:
        pages = args.get("pages", list(range(1, count + 1)))
        if any(not 1 <= n <= count for n in pages):
            raise ValueError
        if name == "ppt.auto_fix":
            if args.get("render_check") or args.get("reviews"):
                return deck_review.optimize(body, pages, args, _inspect, _repair)
            return _fix(deck, pages)
        for n in pages:
            slide_design.arrange(deck, deck.slides[n - 1])
    else:
        return _inspect(name, deck, body, args)
    return local_office._save(deck, "pptx")
