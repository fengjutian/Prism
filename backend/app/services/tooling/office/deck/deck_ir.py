"""Semantic PPT input shared by compact and full tool schemas."""

import re
from copy import deepcopy

from app.services.tooling.office.deck import deck_catalog, deck_standards

# Scenario defaults never override an explicit brand or master.
TEMPLATES = {
    "executive_report": ("executive", "navy", "balanced"),
    "finance": ("analytics", "slate", "compact"),
    "enterprise_training": ("training", "forest", "spacious"),
    "product_launch": ("launch", "indigo", "spacious"),
    "engineering": ("technology", "science", "balanced"),
    "research": ("research", "academic", "compact"),
    "strategy": ("consulting", "ink", "balanced"),
    "marketing": ("editorial", "coral", "spacious"),
    "healthcare": ("research", "mint", "balanced"),
    "operations": ("analytics", "ocean", "balanced"),
}
DESIGNS = {
    "cover": "cover",
    "agenda": "rows",
    "section": "focus",
    "comparison": "comparison",
    "example": "example",
    "columns": "columns",
    "steps": "steps",
    "timeline": "timeline",
    "rows": "rows",
    "summary": "focus",
    "exercise": "steps",
    "quiz": "rows",
    "actions": "steps",
    "quote": "focus",
    "qa": "focus",
}
CHARTS = ("bar", "column", "line", "pie", "area", "stacked", "doughnut", "combo", "radar", "waterfall")
GRAPHICS = ("flow", "architecture", "matrix", "fishbone", "pyramid", "metrics")
COMPONENTS = ("email", "chat", "ticket", "report", "approval", "kpi", "decision", "swimlane", "org_chart", "table")
TYPES = (*DESIGNS, *CHARTS, *GRAPHICS, *COMPONENTS, "data_insight", "image", "icons")
CELL = {"type": ["string", "number"], "maxLength": 180}
TABLE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["columns", "rows"],
    "properties": {
        "columns": {"type": "array", "items": deck_catalog.string(60), "minItems": 2, "maxItems": 8},
        "rows": {
            "type": "array",
            "minItems": 1,
            "maxItems": 100,
            "items": {"type": "array", "minItems": 2, "maxItems": 8, "items": CELL},
        },
        "highlight_rows": {
            "type": "array",
            "uniqueItems": True,
            "items": {"type": "integer", "minimum": 1, "maximum": 100},
        },
    },
}
OPTIONS = {
    "title": deck_catalog.string(200),
    "scenario": deck_catalog.choices(*TEMPLATES),
    "audience": deck_catalog.string(160),
    "duration_minutes": {"type": "integer", "minimum": 1, "maximum": 600},
    "style": deck_catalog.choices(
        "business",
        "executive",
        "analytics",
        "training",
        "technology",
        "research",
        "launch",
        "editorial",
        "consulting",
    ),
    "standards": deck_standards.STANDARD_SCHEMA,
}
FIELDS = {
    "type": deck_catalog.choices(*TYPES),
    "table": TABLE,
    "unit": deck_catalog.string(20),
    "emphasis": deck_catalog.string(80),
}


def records(slide):
    """Compile ordered records into native multi-series data, preserving column order."""
    data = slide.get("data")
    if not isinstance(data, list) or not data or not isinstance(data[0], dict) or not data[0]:
        return
    columns = list(data[0])
    if not all(isinstance(row, dict) and row.keys() == data[0].keys() for row in data):
        return
    if slide.get("type") == "table":
        slide["table"] = {"columns": columns, "rows": [[row[k] for k in columns] for row in data]}
    else:
        if len(columns) < 2 or not all(isinstance(row[columns[0]], str | int | float) for row in data):
            return
        slide["visual"] = {
            "kind": slide["type"] if slide.get("type") in CHARTS else "auto",
            "categories": [str(row[columns[0]]) for row in data],
            "series": [{"name": k, "values": [row[k] for row in data]} for k in columns[1:]],
        }
    del slide["data"]


def normalize(slide):
    kind = slide.get("type")
    if not isinstance(kind, str | type(None)):
        return
    if "message" in slide and "conclusion" not in slide:
        slide["conclusion"] = slide.pop("message")
    if not any(k in slide for k in ("visual", "elements", "blocks", "steps", "table", "layout")):
        records(slide)
    if kind in DESIGNS:
        slide.setdefault("design", DESIGNS[kind])
    if kind in GRAPHICS and "steps" in slide and "visual" not in slide:
        slide["visual"] = {"kind": kind, "items": slide.pop("steps")}
    if "conclusion" in slide and "data" not in slide and "steps" not in slide:
        text, caption = slide.get("text", ""), slide["conclusion"]
        if isinstance(text, str) and isinstance(caption, str):
            slide.pop("conclusion")
            if "visual" in slide and "elements" not in slide and caption and kind not in ("icons", "image"):
                slide["elements"] = [
                    {"kind": "visual", "box": [0.055, 0.21, 0.89, 0.49], "visual": slide.pop("visual")},
                    {"kind": "text", "text": caption, "box": [0.055, 0.73, 0.89, 0.19], "size": 20},
                ]
            else:
                slide["text"] = "\n".join(filter(None, [text, caption]))
    if kind or "table" in slide:
        slide.setdefault("text", "")


def automatic_table(slide):
    # A Markdown separator or explicit tabs provide reliable column boundaries.
    lines = slide.get("text", "").strip().splitlines()
    if len(lines) < 2:
        return
    sep = "\t" if all("\t" in line for line in lines) else "|"
    if sep == "|" and not (len(lines) > 2 and "|" in lines[1] and re.fullmatch(r"[\s:|\-]+", lines[1])):
        return
    cells = [[c.strip() for c in (line.strip("|") if sep == "|" else line).split(sep)] for line in lines]
    if sep == "|":
        cells.pop(1)
    if (
        2 <= len(cells[0]) <= 8
        and all(cells[0])
        and len(cells) <= 101
        and all(len(r) == len(cells[0]) for r in cells)
    ):
        slide.update(type="table", table={"columns": cells[0], "rows": cells[1:]}, text="")


def prepare(args):
    result = deepcopy(args)
    brand = result.setdefault("brand", {})
    if "scenario" in result and not result.get("preserve_layout"):
        style, theme, density = TEMPLATES[result["scenario"]]
        if not brand.get("style") and not brand.get("theme") and not result.get("style"):
            result.setdefault("theme", theme)
        brand.setdefault("style", style)
        brand.setdefault("density", density)
        result.setdefault("standards", {}).setdefault("page_numbers", True)
    if "style" in result and "style" not in args.get("brand", {}):
        brand["style"] = "executive" if result["style"] == "business" else result["style"]
    if not result.get("preserve_layout"):
        for slide in result["slides"]:
            if not any(k in slide for k in ("visual", "elements", "blocks", "layout", "table", "type", "design")):
                automatic_table(slide)
    return result


def timing(args):
    if "duration_minutes" not in args:
        return
    slides = args["slides"]
    left = args["duration_minutes"] * 60 - sum(s.get("seconds", 0) for s in slides)
    pending = [s for s in slides if "seconds" not in s]
    weights = [
        {"cover": 1, "section": 1, "exercise": 5, "quiz": 3, "table": 3, "data_insight": 3}.get(
            s.get("type", s.get("design")), 2
        )
        for s in pending
    ]
    total = sum(weights)
    for slide, w in zip(pending, weights, strict=True):
        slide["seconds"] = max(0, left * w // total)
        left -= slide["seconds"]
        total -= w
