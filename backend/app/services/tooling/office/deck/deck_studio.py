"""PPT authoring contracts, extractive summaries and lossless pagination."""

import json
import math
import re
from copy import deepcopy

from prism_tools.deck_catalog import STUDIO
from prism_tools.deck_catalog import TOOLS as CONTRACTS

from app.services.tooling.office.deck import (
    deck_catalog,
    deck_composition,
    deck_direction,
    deck_intent,
    deck_ir,
    deck_planner,
    deck_visuals,
)

TOOLS = {name: CONTRACTS[name] for name in STUDIO}
COLOR = {"type": "string", "pattern": "^[a-fA-F0-9]{6}$"}
ASSET = {"type": "string", "pattern": "^[a-zA-Z0-9_-]{1,80}$"}
PROFILE = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        **deck_direction.DIRECTION,
        "theme": deck_catalog.THEME,
        "font": deck_catalog.string(64),
        "footer": deck_catalog.string(100),
        "palette": {"type": "array", "minItems": 3, "maxItems": 3, "items": COLOR},
        "logo_artifact_id": ASSET,
        "assets": {
            "type": "object",
            "maxProperties": 25,
            "additionalProperties": ASSET,
            "propertyNames": {"pattern": "^[\\w -]{1,40}$"},
        },
        "preferred_design": deck_catalog.choices(
            "columns", "rows", "focus", "comparison", "steps", "example", "timeline"
        ),
    },
}
BOX = {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "number", "minimum": 0, "maximum": 1}}
ELEMENTS = {
    "type": "array",
    "minItems": 1,
    "maxItems": 20,
    "items": {
        "oneOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "box", "text"],
                "properties": {
                    "kind": {"const": "text"},
                    "box": BOX,
                    "text": deck_catalog.string(900),
                    "size": {"type": "integer", "minimum": 12, "maximum": 60},
                    "bold": {"type": "boolean"},
                    "color": COLOR,
                },
            },
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "box", "icon"],
                "properties": {
                    "kind": {"const": "icon"},
                    "box": BOX,
                    "icon": deck_catalog.string(80),
                    "color": COLOR,
                },
            },
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "box", "visual"],
                "properties": {
                    "kind": {"const": "visual"},
                    "box": BOX,
                    "visual": {"oneOf": [*deck_visuals.VISUAL["oneOf"][:2], *deck_visuals.VISUAL["oneOf"][3:]]},
                },
            },
        ]
    },
}
OPTIONS = {
    "use_library": {"type": "boolean"},
    "directions": {"type": "integer", "minimum": 1, "maximum": 3},
    "preserve_layout": {"type": "boolean"},
    "auto_split": {"type": "boolean"},
    "variants": {"type": "integer", "minimum": 1, "maximum": 3},
    "brand": PROFILE,
    "use_memory": {"type": "boolean"},
    "independent": {"type": "boolean"},
}


def _chart_number(value):
    if (
        not isinstance(value, str)
        or len(value) > 64
        or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value)
    ):
        return value
    try:
        number = json.loads(value)
    except ValueError:
        return value
    return number if math.isfinite(number) else value


def _normalize_canvas(slide, elements):
    if not isinstance(elements, list) or not elements:
        return
    slide.setdefault("text", "")
    if slide.get("design") == "metrics":
        slide["design"] = "auto"
    for element in elements:
        box = element.get("box") if isinstance(element, dict) else None
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(type(v) in (int, float) and 0 <= v <= 1 for v in box)
        ):
            return
        x, y, w, h = box
        bottom = y + h
        if 0.18 <= y < 0.20 and bottom >= 0.22:
            box[1] = 0.20
            box[3] = round(bottom - box[1], 8)
        if 0.94 < bottom <= 0.960001 and box[1] <= 0.92:
            box[3] = round(0.94 - box[1], 8)
    # Place a separate visual only in a clear band, preserving every text box.
    if not isinstance(slide.get("visual"), dict) or not all(e.get("kind") == "text" for e in elements):
        return
    top = min(e["box"][1] for e in elements)
    right = max(e["box"][0] + e["box"][2] for e in elements)
    if top >= 0.56:
        bounds = [0.05, 0.21, 0.9, round(top - 0.24, 8)]
    elif right <= 0.61:
        bounds = [round(right + 0.02, 8), 0.22, round(0.95 - right, 8), 0.66]
    else:
        return
    elements.append({"kind": "visual", "visual": slide.pop("visual"), "box": bounds})


def normalize_diagrams(args):
    """Normalize model-serialized chart numbers and XML arrays before validation."""
    if not isinstance(args.get("slides"), list):
        return args
    result = deepcopy(args)
    for slide in result["slides"]:
        if not isinstance(slide, dict):
            continue
        deck_ir.normalize(slide)
        deck_intent.compile_slide(slide)
        elements = slide.get("elements")
        if slide.get("visual") or slide.get("blocks"):
            slide.setdefault("text", "")
        _normalize_canvas(slide, elements)
        for item in [slide, *(elements if isinstance(elements, list) else [])]:
            visual = item.get("visual") if isinstance(item, dict) else None
            if not isinstance(visual, dict) or not isinstance(visual.get("kind"), str):
                continue
            kind = visual["kind"]
            if kind in deck_visuals.CHARTS or kind == "auto":
                series = visual.get("series")
                for entry in series if isinstance(series, list) else []:
                    if isinstance(entry, dict) and isinstance(entry.get("values"), list):
                        entry["values"] = [_chart_number(v) for v in entry["values"]]
            if kind not in deck_visuals.DIAGRAMS:
                continue
            items = visual.get("items")
            if isinstance(items, dict) and items.keys() == {"item"} and isinstance(items["item"], list):
                visual["items"] = items["item"]
    return result


def contract(name, schema):
    result = deepcopy(schema)
    props = result["properties"]
    if name == "ppt.design_memory":
        props["image_query"] = deck_catalog.string(160)
    if name == "ppt.icon_library":
        props.update(
            query=deck_catalog.string(80),
            offset={"type": "integer", "minimum": 0},
            limit={"type": "integer", "minimum": 1, "maximum": 100},
        )
    if name == "ppt.save_design":
        props.update(profile=PROFILE, forget={"const": True})
        result["oneOf"] = [{"required": ["profile"]}, {"required": ["forget"]}]
    if name == "ppt.content_reduce":
        props.update(max_points={"type": "integer", "minimum": 1, "maximum": 12}, independent={"type": "boolean"})
    if name == "ppt.layout_candidates":
        props["slides"]["items"]["properties"]["blocks"] = deck_composition.BLOCKS
    return result


def extract_points(text, max_points=4):
    sentences = list(
        dict.fromkeys(s.strip() for s in re.split(r"\n+|(?<=[。！？])|(?<=[.!?])\s+", text) if s.strip())
    )
    priority = re.compile(
        r"\d|风险|限制|决定|结论|禁止|不|必须|仅|未|\b(?:not|risk|must|only|decision|except)\b", re.I
    )
    important = {i for i, s in enumerate(sentences) if priority.search(s)}
    terms = [set(re.findall(r"[\u4e00-\u9fff]|[a-z0-9]+", s.casefold())) for s in sentences]
    counts = {}
    for words in terms:
        for word in words:
            counts[word] = counts.get(word, 0) + 1

    def rank(i):
        return (i in important, i == 0, sum(counts[w] for w in terms[i]) / max(1, len(terms[i])) ** 0.5)

    order = sorted(range(len(sentences)), key=rank, reverse=True)
    chosen = set(order[:max_points]) | important
    return {
        "points": [s for i, s in enumerate(sentences) if i in chosen],
        "notes": text,
        "method": "extractive",
        "exceeds_target": len(chosen) > max_points,
    }


def _chunks(text, cap):
    rest = text
    while deck_composition._units(rest) > cap:
        width = 0
        last = 0
        for i, ch in enumerate(rest):
            width += deck_composition._units(ch)
            if width > cap:
                break
            if ch in "。！？；，,; \n":
                last = i + 1
        cut = last if last >= i // 2 else i
        yield rest[:cut]
        rest = rest[cut:]
    if rest:
        yield rest


def paginate(args, *, adaptive=False):
    automatic = adaptive and "auto_split" not in args
    if args.get("preserve_layout") or not (automatic or args.get("auto_split")):
        return args
    result = deepcopy(args)
    out = []
    for spec in result["slides"]:
        if (
            any(k in spec for k in ("elements", "visual", "layout", "table", "type"))
            or spec.get("design") == "cover"
        ):
            out.append(spec)
            continue
        groups = []
        cap = 60 if args.get("aspect_ratio") == "4:3" else 80
        density = args.get("brand", {}).get("density", "balanced")
        cap = int(cap * {"compact": 1.15, "balanced": 1, "spacious": 0.8}[density])
        blocks = spec.get("blocks") or [{"body": line} for line in spec["text"].splitlines() if line.strip()]
        if automatic:
            units = sum(deck_composition._units(b.get("heading", "") + b["body"]) for b in blocks)
            if (
                spec.get("design", "auto") != "auto"
                or (units <= cap * 2 and len(blocks) <= 6)
                or (not spec.get("blocks") and deck_direction.native_visual(spec))
            ):
                out.append(spec)
                continue
        for block in blocks:
            for piece in _chunks(block["body"], cap):
                groups.append({**block, "body": piece})
        if not groups:
            out.append(spec)
            continue
        size = 2 if density == "spacious" or spec.get("design") in ("comparison", "example") else 3
        count = (len(groups) + size - 1) // size
        width, extra = divmod(len(groups), count)
        start = 0
        for i in range(count):
            end = start + width + int(i < extra)
            page = {**spec, "blocks": groups[start:end], "condense": False}
            if count > 1:
                page["title"] = f"{spec['title']} ({i + 1}/{count})"
                page["design"] = spec["design"] if spec.get("design") in ("comparison", "example") else "rows"
                if "seconds" in spec:
                    page["seconds"] = spec["seconds"] // count + int(i < spec["seconds"] % count)
                if i:
                    page.pop("notes", None)
            start = end
            out.append(page)
    if len(out) > 100:
        raise ValueError
    result["slides"] = out
    return result


def candidates(spec):
    if any(k in spec for k in ("layout", "visual", "elements", "table", "type")) or spec.get("design") == "cover":
        return []
    return deck_planner.ranked(spec)
