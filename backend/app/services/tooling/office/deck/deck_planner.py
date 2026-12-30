"""Deck-wide art direction and content-aware layout selection."""

import re

from app.services.tooling.office.deck import deck_catalog, deck_composition, deck_direction


def theme_for(context):
    for pattern, theme in (
        (r"学术|论文|academic|research", "academic"),
        (r"技术|科技|engineering|technical", "science"),
        (r"年会|发布会|launch|keynote", "indigo"),
        (r"培训|workshop|training", "forest"),
        (r"管理层|经营|board|executive", "navy"),
    ):
        if re.search(pattern, context, re.I):
            return theme
    return "business"


def relation(spec, parts):
    labels = [heading or body for heading, body in parts]
    if len(labels) >= 2:
        for pattern, kind in (
            (
                r"^(?:20\d\d|Q[1-4]\b|第\s*[\d一二三四五六七八九十]+\s*[天周月季年]|周[一二三四五六日]|\d+月|(?:day|week|phase)\s*\d)",
                "timeline",
            ),
            (r"^(?:步骤|step\s*|第.{1,3}步|[①-⑩]|\d+[.、)])", "steps"),
        ):
            if all(re.search(pattern, label, re.I) for label in labels):
                return kind
        pair = " ".join(labels)
        if re.search(r"原始.*输出|输入.*输出|input.*output", pair, re.I | re.S):
            return "example"
        if re.search(
            r"之前.*之后|改造前.*改造后|现状.*目标|优点.*缺点|before.*after|pros.*cons", pair, re.I | re.S
        ):
            return "comparison"
    return deck_composition.choose_design(spec["title"], 1, 2, len(parts))


def ranked(spec):
    parts = deck_composition._sections(spec)
    n = len(parts)
    if not 2 <= n <= 6:
        return []
    longest = max(deck_composition._units(h + b) for h, b in parts)
    kind = relation(spec, parts)
    scores = {"rows": 82, "comparison": 87 if n == 2 else 65, "example": 78 if n == 2 else 62}
    if n <= 5:
        scores["steps"] = 74
        if kind == "timeline":
            scores["timeline"] = 100
    if (
        n == 4
        and all(h for h, _ in parts)
        and re.search("共同点|小结|总结|结论|takeaway|summary", parts[-1][0], re.I)
    ):
        scores["columns"] = 100
    if n <= 3:
        scores["columns"] = 91 if longest <= 45 else 60
    if kind in scores and kind not in ("columns", "rows"):
        scores[kind] = 100
    elif longest > 45:
        scores["rows"] = 98
    elif n == 2 and all(h for h, _ in parts):
        scores["comparison"] = 95
    return [{"design": k, "fit": scores[k]} for k in sorted(scores, key=scores.get, reverse=True)[:3]]


def plan(args, *, outline=False):
    slides = []
    sequence = []
    locked = []
    brand = args.get("brand", {})
    theme = args.get("theme") or (
        "business" if args.get("preserve_layout") else theme_for(args["slides"][0]["title"])
    )
    theme, direction = deck_direction.guidance(args, theme)
    for index, raw in enumerate(args["slides"]):
        slide = dict(raw)
        fixed = next((key for key in ("elements", "visual", "layout", "table") if key in slide), None)
        if not fixed and "design" not in slide:
            fixed = slide.get("type")
        design = slide.get("design", "auto")
        if fixed or design != "auto" or args.get("preserve_layout") or (index and brand.get("preferred_design")):
            locked.append(index)
        if fixed:
            design = fixed
        elif design == "auto" and not args.get("preserve_layout"):
            if not index and len(args["slides"]) > 1:
                design = "cover"
            elif index and brand.get("preferred_design"):
                design = brand["preferred_design"]
                slide["condense"] = False
            elif outline:
                design = deck_composition.choose_design(slide["title"], index, len(args["slides"]))
                if design == "rows" and sequence[-2:] == ["rows", "rows"]:
                    design = "columns"
            else:
                options = ranked(slide)
                design = (
                    options[0]["design"]
                    if options
                    else deck_composition.prepare_slide(slide, index, len(args["slides"]))[0]
                )
                if (
                    options
                    and design == "columns"
                    and options[0]["fit"] < 100
                    and sequence[-2:] == ["columns", "columns"]
                ):
                    design = "rows"
            if index not in locked and design in ("columns", "comparison", "example") and direction["avoid_cards"]:
                design = "rows"
            if not outline and index not in locked and design != "cover":
                design = deck_direction.compose(slide, design, direction)
                if "elements" in slide or "visual" in slide:
                    locked.append(index)
            if "elements" not in slide and "visual" not in slide:
                slide["design"] = design
        sequence.append(design)
        slides.append(slide)
    visual = {
        "theme": theme,
        "palette": brand.get("palette", deck_catalog.THEMES[theme].split()),
        "font": brand.get("font", "Microsoft YaHei"),
        "aspect_ratio": args.get("aspect_ratio", "16:9"),
        "sequence": sequence,
        "direction": direction,
        "assets": deck_direction.asset_plan(slides, direction),
    }
    return {
        **args,
        "theme_locked": bool(
            args.get("theme") or brand.get("palette") or brand.get("style") or brand.get("theme")
        ),
        "theme": theme,
        "slides": slides,
        "visual_plan": visual,
        "locked_pages": locked,
    }
