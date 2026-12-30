"""Representative renders and final cross-page review."""

import asyncio
import io
from copy import deepcopy

import jsonschema
from PIL import Image
from pptx import Presentation
from prism_tools.engines.local import local_office

from app.core.errors import AppError
from app.services.tooling.core.work_progress import current
from app.services.tooling.office.deck import deck_catalog, deck_delivery, deck_pipeline, deck_review


def montage(images):
    thumbs = []
    for raw in images:
        with Image.open(io.BytesIO(raw)) as img:
            img.thumbnail((1200, 1200))
            thumbs.append(img.convert("RGB"))
    out = Image.new("RGB", (sum(i.width for i in thumbs), max(i.height for i in thumbs)), "white")
    x = 0
    for img in thumbs:
        out.paste(img, (x, 0))
        x += img.width
    stream = io.BytesIO()
    out.save(stream, format="PNG")
    return stream.getvalue()


async def compare(args, generate, inspect, sheet, route, ask):
    """Use the cover and one eligible body page, with locked layouts left intact."""
    count = args.get("directions", 1)
    if count < 2 or args.get("preserve_layout"):
        return args, []
    slides = args["slides"]
    sample = next((i for i in range(1, len(slides)) if i not in args["locked_pages"]), None)
    indices = [0] if sample is None else [0, sample]
    trials = []
    themes = list(dict.fromkeys([args["theme"], "editorial", "science", "navy"]))
    for index in range(count):
        proposal = deepcopy(args)
        if not args.get("theme_locked"):
            proposal["theme"] = themes[index]
        if index and not args["visual_plan"]["direction"]["avoid_cards"]:
            for i, s in enumerate(proposal["slides"]):
                if i and i not in args["locked_pages"] and s.get("design") in ("columns", "rows"):
                    if s["design"] == "columns":
                        s["design"] = "rows"
                    elif 2 <= len(s["text"].splitlines()) <= 3 and not s.get("blocks"):
                        s["design"] = "columns"
        preview = {**proposal, "slides": [proposal["slides"][i] for i in indices]}
        _, data = await asyncio.to_thread(generate, preview)
        result = await asyncio.to_thread(inspect, data)
        blocked = sum(bool(deck_review._issues(row)) for row in result["pages"])
        details = {
            "theme": proposal["theme"],
            "pages": [i + 1 for i in indices],
            "technical": result["score"],
            "blocked": blocked,
            "layouts": [s.get("design", "visual") for s in preview["slides"]],
        }
        trials.append((proposal, details, data))
    if route:
        pictures = [
            await asyncio.to_thread(sheet, data, list(range(1, len(indices) + 1))) for _, _, data in trials
        ]
        response = await ask(
            route,
            "Rate the alternative decks left to right for hierarchy, relevance and coherence. "
            'Return {"scores":[0,0]} with one score 0-100 per deck.',
            {"count": count},
            montage(pictures),
        )
        jsonschema.validate(
            response,
            {
                "type": "object",
                "required": ["scores"],
                "properties": {
                    "scores": {
                        "type": "array",
                        "minItems": count,
                        "maxItems": count,
                        "items": {"type": "number", "minimum": 0, "maximum": 100},
                    }
                },
            },
        )
        for (_, details, _), value in zip(trials, response["scores"], strict=True):
            details["visual"] = value

    def rank(trial):
        row = trial[1]
        return -row["blocked"], row["technical"] + row.get("visual", 0)

    best, selected, _ = max(trials, key=rank)
    selected["selected"] = True
    plan = best["visual_plan"]
    plan["theme"] = best["theme"]
    if best["theme"] != args["theme"]:
        plan["direction"]["style"] = {"editorial": "editorial", "science": "technology", "navy": "executive"}[
            best["theme"]
        ]
    plan["palette"] = best.get("brand", {}).get("palette", deck_catalog.THEMES[best["theme"]].split())
    for i, slide in enumerate(best["slides"]):
        if i not in best["locked_pages"]:
            plan["sequence"][i] = slide.get("design", plan["sequence"][i])
    return best, [row for _, row, _ in trials]


async def overview(body, count, sheet, ask, route):
    pictures = []
    for pages in deck_delivery.batches(count):
        pictures.append(await asyncio.to_thread(sheet, body, pages))
    result = await ask(
        route,
        "Evaluate the complete deck in page order. Score consistency, rhythm and narrative each 0-100. "
        'Return only {"consistency":90,"rhythm":80,"narrative":80,"revise":[2]} '
        "using valid page numbers.",
        {"pages": count},
        montage(pictures),
    )
    fields = {k: {"type": "integer", "minimum": 0, "maximum": 100} for k in ("consistency", "rhythm", "narrative")}
    fields["revise"] = {
        "type": "array",
        "uniqueItems": True,
        "items": {"type": "integer", "minimum": 1, "maximum": count},
    }
    jsonschema.validate(
        result, {"type": "object", "required": list(fields), "properties": fields, "additionalProperties": False}
    )
    return result


def refine(body, requests):
    deck = Presentation(io.BytesIO(body))
    for n, action in requests.items():
        slide = deck.slides[n - 1]
        if action == "reflow":
            deck_pipeline._repair(deck, slide)
        elif action == "align":
            boxes = [s for s in slide.shapes if s.has_text_frame and s.text.strip()]
            for shape in boxes:
                anchor = next(
                    (
                        b
                        for b in boxes
                        if 0 < shape.left - b.left < deck.slide_width * 0.012
                        and (shape.top >= b.top + b.height or b.top >= shape.top + shape.height)
                    ),
                    None,
                )
                if anchor is not None:
                    shape.left = anchor.left
        else:
            deck_review._adjust(slide, action)
    return local_office._save(deck, "pptx")[1]


async def repair(body, report, rows, locked, inspect):
    repairs = {}
    for _ in range(2):
        revised, after, applied = await _repair_once(body, report, rows, locked, inspect)
        if not applied:
            break
        repairs.update(applied)
        body, report = revised, after
        if report.get("passed"):
            break
        # Visual scores describe the old bytes. Only use freshly measured geometry on pass two.
        rows = [{} for _ in rows]
    return body, report, repairs


async def _repair_once(body, report, rows, locked, inspect):
    requests = {}
    for i, (page, row) in enumerate(zip(report["pages"], rows, strict=True)):
        if i in locked:
            continue
        action = row.get("action")
        if any(issue[0] in ("outside", "overlap") for issue in page["issues"]):
            requests[i + 1] = "reflow"
        elif action in ("fit", "align", "emphasize_title"):
            requests[i + 1] = action
        elif any(issue[0] in ("clipped", "missing_text") for issue in page["issues"]):
            requests[i + 1] = "fit"
    if not requests:
        return body, report, {}
    if work := current.get():
        for page in requests:
            work.update("repair", page, len(rows))
    revised = await asyncio.to_thread(refine, body, requests)
    try:
        after = await asyncio.to_thread(inspect, revised)
    except AppError:
        return body, report, {}
    if any(
        deck_review._issues(b) - deck_review._issues(a) or b["score"] < a["score"]
        for a, b in zip(report["pages"], after["pages"], strict=True)
    ):
        return body, report, {}
    if all(not rows[n - 1].get("action") or rows[n - 1]["action"] == "none" for n in requests) and not any(
        b["score"] > a["score"] for a, b in zip(report["pages"], after["pages"], strict=True)
    ):
        return body, report, {}
    return revised, after, requests
