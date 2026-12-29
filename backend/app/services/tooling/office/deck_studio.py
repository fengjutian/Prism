"""PPT authoring contracts, extractive summaries and lossless pagination."""

import re
from copy import deepcopy

from app.services.tooling.office import deck_catalog, deck_composition, deck_visuals

TOOLS = {
    "ppt.icon_library": ("按中文类别或英文图标名检索本地图标", "", True),
    "ppt.content_reduce": ("从原文提取关键句并保留数字、风险与限制，返回原文讲稿", "text", True),
    "ppt.design_memory": ("读取当前用户保存的 PPT 品牌、素材引用和设计偏好", "", True),
    "ppt.save_design": ("按用户明确要求保存或删除个人 PPT 品牌、素材引用和设计偏好", "", False),
    "ppt.layout_candidates": ("根据内容块生成多个版式候选并按适配度排序", "slides", True),
}
COLOR = {"type": "string", "pattern": "^[a-fA-F0-9]{6}$"}
ASSET = {"type": "string", "pattern": "^[a-zA-Z0-9_-]{1,80}$"}
PROFILE = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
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
    "preserve_layout": {"type": "boolean"},
    "auto_split": {"type": "boolean"},
    "variants": {"type": "integer", "minimum": 1, "maximum": 3},
    "brand": PROFILE,
    "use_memory": {"type": "boolean"},
    "independent": {"type": "boolean"},
}


def normalize_diagrams(args):
    """Unwrap only the unambiguous XML-style array wrapper before schema validation."""
    if not isinstance(args.get("slides"), list):
        return args
    result = deepcopy(args)
    for slide in result["slides"]:
        if not isinstance(slide, dict):
            continue
        elements = slide.get("elements")
        for item in [slide, *(elements if isinstance(elements, list) else [])]:
            visual = item.get("visual") if isinstance(item, dict) else None
            if not isinstance(visual, dict) or visual.get("kind") not in deck_visuals.DIAGRAMS:
                continue
            items = visual.get("items")
            if isinstance(items, dict) and items.keys() == {"item"} and isinstance(items["item"], list):
                visual["items"] = items["item"]
    return result


def contract(name, schema):
    result = deepcopy(schema)
    props = result["properties"]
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


def paginate(args):
    if not args.get("auto_split"):
        return args
    result = deepcopy(args)
    out = []
    for spec in result["slides"]:
        if "elements" in spec or "visual" in spec or spec.get("design") == "cover":
            out.append(spec)
            continue
        groups = []
        cap = 60 if args.get("aspect_ratio") == "4:3" else 80
        blocks = spec.get("blocks") or [{"body": line} for line in spec["text"].splitlines() if line.strip()]
        for block in blocks:
            for piece in _chunks(block["body"], cap):
                groups.append({**block, "body": piece})
        if not groups:
            out.append(spec)
            continue
        size = 2 if spec.get("design") in ("comparison", "example") else 3
        count = (len(groups) + size - 1) // size
        width, extra = divmod(len(groups), count)
        start = 0
        for i in range(count):
            end = start + width + int(i < extra)
            page = {**spec, "blocks": groups[start:end], "condense": False}
            if count > 1:
                page["title"] = f"{spec['title']} ({i + 1}/{count})"
                page["design"] = "rows" if size == 3 else spec["design"]
                if i:
                    page.pop("notes", None)
            start = end
            out.append(page)
    if len(out) > 100:
        raise ValueError
    result["slides"] = out
    return result


def candidates(spec):
    blocks = spec.get("blocks") or [{"body": s} for s in spec["text"].splitlines() if s.strip()]
    n = len(blocks)
    if (
        "layout" in spec
        or n < 2
        or n > 6
        or "visual" in spec
        or "elements" in spec
        or spec.get("design") == "cover"
    ):
        return []
    preferred = spec.get("design", "auto")
    if preferred == "auto":
        preferred = deck_composition.choose_design(spec["title"], 1, 2, n)
    widths = [deck_composition._units(b["body"]) for b in blocks]
    scores = {"rows": 82, "steps": 76, "comparison": 95 if n == 2 else 66, "example": 90 if n == 2 else 63}
    if n <= 3:
        scores["columns"] = 94 if max(widths) < 45 else 65
    if n > 5:
        del scores["steps"]
    if preferred in scores:
        scores[preferred] += 12
    return [{"design": k, "fit": min(100, v)} for k, v in sorted(scores.items(), key=lambda item: -item[1])[:3]]
