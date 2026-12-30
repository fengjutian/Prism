"""Bounded art direction. No generated files or network access in the planner."""

import re

from app.services.tooling.office.deck import deck_catalog, deck_composition, deck_intelligence, deck_visuals

STYLES = {
    "consulting": ("slate", "architectural photography", 0.64, 21),
    "analytics": ("sky", "data illustration", 0.68, 20),
    "executive": ("navy", "documentary photography", 0.65, 23),
    "editorial": ("editorial", "editorial photography", 0.60, 22),
    "technology": ("science", "isometric technical illustration", 0.62, 21),
    "training": ("forest", "instructional illustration", 0.57, 22),
    "launch": ("indigo", "studio product photography", 0.67, 24),
    "research": ("academic", "scientific illustration", 0.55, 20),
}
DIRECTION = {
    "style": deck_catalog.choices(*STYLES),
    "density": deck_catalog.choices("compact", "balanced", "spacious"),
    "imagery": deck_catalog.choices("photo", "illustration", "native"),
    "avoid_dark": {"type": "boolean"},
    "avoid_cards": {"type": "boolean"},
}


def guidance(args, theme):
    prefs = args.get("brand", {})
    chosen = prefs.get("style") or next((k for k, v in STYLES.items() if v[0] == theme), "executive")
    if prefs.get("style") and "theme" not in args and not prefs.get("theme"):
        theme = STYLES[chosen][0]
    if (
        prefs.get("avoid_dark")
        and "theme" not in args
        and theme in {"dark", "plum", "ocean", "gold", "wine", "indigo", "graphite"}
    ):
        theme = "navy"
    _, image, width, size = STYLES[chosen]
    density = prefs.get("density", "balanced")
    size += {"compact": -2, "balanced": 0, "spacious": 2}[density]
    return theme, {
        "style": chosen,
        "imagery": prefs.get("imagery", image),
        "density": density,
        "primary_width": width,
        "body_pt": size,
        "avoid_cards": prefs.get("avoid_cards", False),
    }


def assign_assets(args):
    """Only bind exact user-supplied aliases. document_inputs resolves permissions next."""
    assets = args.get("brand", {}).get("assets", {})
    if not assets or args.get("preserve_layout") or args.get("brand", {}).get("imagery") == "native":
        return args
    slides = []
    for i, raw in enumerate(args["slides"]):
        slide = dict(raw)
        alias = next(
            (key for key in (f"page_{i + 1}", slide["title"], "cover" if not i else None) if key in assets), None
        )
        if (
            alias in assets
            and slide.get("type") in (None, "cover", "image")
            and not any(k in slide for k in ("blocks", "visual", "elements", "layout", "table"))
            and (slide.get("design", "auto") in ("auto", "cover") or alias == f"page_{i + 1}")
            and len(slide["text"]) <= 180
        ):
            slide["visual"] = {"kind": "image", "asset": alias, "fit": "contain"}
            if not i and len(args["slides"]) > 1:
                slide["design"] = "cover"
        slides.append(slide)
    return {**args, "slides": slides}


def native_visual(slide):
    lines = [s.strip() for s in slide["text"].splitlines() if s.strip()]
    if re.search(r"架构|architecture", slide["title"], re.I):
        paths = [re.split(r"\s*(?:->|→)\s*", line) for line in lines]
        if all(2 <= len(path) <= 5 for path in paths):
            levels = {}
            edges = {}
            for path in paths:
                for i, label in enumerate(path):
                    if not label or len(label) > 48 or levels.setdefault(label, i) != i:
                        return None
                for source, target in zip(path, path[1:], strict=False):
                    edges[source, target] = {"source": source, "target": target}
            layers = [
                [key for key, value in levels.items() if value == i] for i in range(max(levels.values()) + 1)
            ]
            if max(map(len, layers)) <= 5 and len(edges) <= 36:
                return {"kind": "architecture", "layers": layers, "links": list(edges.values())}
    if not 2 <= len(lines) <= 24:
        return None
    chart = deck_intelligence.chart_from_lines(lines, slide["title"])
    if chart:
        if chart["kind"] == "auto":
            chart["kind"] = deck_visuals.chart_kind(chart["categories"])
        return chart
    kind = next(
        (
            k
            for pattern, k in [(r"架构|architecture", "architecture"), (r"流程|workflow|流程图", "flow")]
            if re.search(pattern, slide["title"], re.I)
        ),
        None,
    )
    if kind and len(lines) <= 5 and max(map(deck_composition._units, lines)) <= 16:
        return {"kind": kind, "items": lines}
    return None


def compose(slide, design, direction):
    if slide.get("blocks") or not slide.get("text"):
        return design
    visual = native_visual(slide)
    if visual:
        slide["visual"] = visual
        return visual["kind"]
    parts = deck_composition._sections(slide)
    if (
        direction["style"] in ("consulting", "analytics")
        and not direction["avoid_cards"]
        and len(parts) == 4
        and all(h and b and deck_composition._units(h + b) <= 55 for h, b in parts)
        and design not in ("timeline", "steps")
    ):
        slide["elements"] = []
        for i, (heading, body) in enumerate(parts):
            x, y = 0.06 + (i % 2) * 0.46, 0.23 + (i // 2) * 0.35
            slide["elements"].extend(
                [
                    {
                        "kind": "text",
                        "text": heading,
                        "box": [x, y, 0.415, 0.1],
                        "bold": True,
                        "size": direction["body_pt"] + 3,
                    },
                    {
                        "kind": "text",
                        "text": body,
                        "box": [x, y + 0.105, 0.415, 0.21],
                        "size": direction["body_pt"],
                    },
                ]
            )
        return "quadrants"
    if len(parts) != 2 or design not in ("columns", "rows", "focus"):
        return design
    lines = [f"{h}：{b}" if h else b for h, b in parts]
    sizes = [deck_composition._units(s) for s in lines]
    metric = re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:%|万|亿|倍|x)", lines[0])
    if max(sizes) > 110 or (not metric and (min(sizes) < 2 or max(sizes) < max(18, 2 * min(sizes)))):
        return design
    width = direction["primary_width"]
    left = width if sizes[0] >= sizes[1] else 1 - width
    slide["elements"] = [
        {
            "kind": "text",
            "text": lines[0],
            "size": 42 if metric and len(lines[0]) <= 7 else direction["body_pt"],
            "bold": bool(metric),
            "box": [0.06, 0.29, left - 0.08, 0.53],
        },
        {
            "kind": "text",
            "text": lines[1],
            "size": direction["body_pt"],
            "box": [left + 0.02, 0.29, 0.92 - left, 0.53],
        },
    ]
    return "metric" if metric else "asymmetric"


def asset_plan(slides, direction):
    result = []
    for n, s in enumerate(slides, 1):
        kind = s.get("visual", {}).get("kind")
        if not kind and "elements" in s:
            kind = "canvas"
        if (
            not kind
            and (n == 1 or s.get("image_brief"))
            and direction["imagery"] != "native"
            and not s.get("blocks")
        ):
            kind = "image_brief"
        item = {"page": n, "kind": kind or "text"}
        if kind == "image_brief":
            item.update(
                brief=s.get("image_brief")
                or f"{s['title']}, {direction['imagery']}, centered subject, portrait, no text",
                fit="contain",
            )
        result.append(item)
    return result
