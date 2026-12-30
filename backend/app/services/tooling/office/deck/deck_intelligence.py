"""Deterministic planning, numeric evidence checks and deck scoring."""

import re
from decimal import Decimal

ARCS = {
    "training": (
        r"培训|教学|入门|training|workshop|beginner",
        "学习目标|常见误区|操作示范|动手练习|结果核对|进阶应用|复习与反馈",
        "Learning goals|Common mistakes|Demonstration|Guided practice|Check the result|Advanced use|Feedback",
    ),
    "launch": (
        r"发布|产品演示|launch|keynote",
        "用户难题|产品价值|场景演示|方案对比|使用反馈|上线计划|采用条件",
        "Customer problem|Value proposition|Product demo|Alternatives|Feedback|Rollout|Adoption",
    ),
    "decision": (
        r"决策|董事|管理层|领导|预算|executive|board|decision",
        "建议与决策事项|事实依据|成本与收益|备选方案|主要风险|实施路径|验收标准",
        "Decision requested|Evidence|Costs and benefits|Alternatives|Risks|Execution|Success criteria",
    ),
    "research": (
        r"研究|学术|论文|research|thesis",
        "研究问题|已有证据|方法与样本|主要发现|局限性|讨论|后续验证",
        "Research question|Prior evidence|Methods and sample|Findings|Limitations|Discussion|Next experiment",
    ),
    "briefing": (
        r".*",
        "现状与问题|事实与数据|可选方案|建议方案|实施路径|风险与应对|效果衡量",
        "Context|Evidence|Options|Recommendation|Execution|Risks|Measurement",
    ),
}


def story_arc(args):
    context = " ".join(args.get(k, "") for k in ("occasion", "audience", "topic"))
    for key, (pattern, zh, en) in ARCS.items():
        if re.search(pattern, context, re.I):
            sections = (en if args.get("language") == "en" else zh).split("|")
            length = min(7, max(1, args.get("minutes", 5) - 1))
            return key, sections[:length]


def image_jobs(slides, direction):
    if direction["imagery"] == "native":
        return []
    jobs = []
    for n, slide in enumerate(slides, 1):
        if any(key in slide for key in ("visual", "elements", "layout", "blocks")):
            continue
        if n != 1 and (
            n == len(slides)
            or not re.search(
                r"场景|案例|示范|演示|产品|应用|demo|case study|product|example", slide["title"], re.I
            )
        ):
            continue
        jobs.append(
            {
                "page": n,
                "tool": "media.generate_image",
                "arguments": {"prompt": slide["image_brief"], "size": "1024x1536", "ppt_quality": "check"},
                "asset": f"page_{n}",
            }
        )
        if len(jobs) == 4:
            break
    return jobs


def chart_from_lines(lines, title):
    pairs = [
        re.fullmatch(
            r"([^:：\n]{1,30})[:：]\s*(-?\d{1,10}(?:\.\d{1,4})?)\s*(%|万元|亿元|元|万|亿|人|台|件|次|天|小时)?",
            line,
        )
        for line in lines
    ]
    if not all(pairs) or len({m[3] for m in pairs}) != 1:
        return None
    labels = [m[1].strip() for m in pairs]
    if len(set(labels)) != len(labels) or not all(labels):
        return None
    unit = pairs[0][3] or ""
    values = [Decimal(m[2]) for m in pairs]
    share = re.search(r"占比|份额|构成|share|breakdown", title, re.I)
    if not (
        share
        or unit
        or re.search(
            r"统计|趋势|销量|营收|增长|分布|数据|数量|销售|收入|利润|sales|revenue|trend|volume|count", title, re.I
        )
    ):
        return None
    kind = (
        "pie" if share and unit == "%" and sum(values) == 100 and min(values) >= 0 and len(values) <= 6 else "auto"
    )
    suffix = f" ({unit})" if unit and unit not in title else ""
    return {
        "kind": kind,
        "categories": labels,
        "series": [{"name": title[: 60 - len(suffix)] + suffix, "values": list(map(float, values))}],
    }


# Compare only named facts with an explicit period or scope. Do not equate
# unrelated values (e.g. regional sales and a company-wide total).
_FACT = re.compile(
    r"^(.{1,64}?)\s*[:：=]\s*([+-]?\d{1,15}(?:\.\d{1,6})?)\s*(%|万元|亿元|元|万|亿|人|台|件|次|天|小时)?[。;；]?$"
)
_SCOPE = re.compile(r"20\d{2}|Q[1-4]\b|第.季度|截至|FY\d+", re.I)


def audit_deck(deck, pages, reference):
    known = {}
    for line in reference.splitlines():
        if match := _FACT.fullmatch(line.strip()):
            known.setdefault((match[1].casefold(), match[3]), set()).add(Decimal(match[2]))
    seen = {}
    for row in pages:
        slide = deck.slides[row["page"] - 1]
        title = slide.shapes.title
        heading = title.text if title is not None else ""
        text = [s.text.strip() for s in slide.shapes if s.has_text_frame and s.text.strip()]
        lines = [line.strip() for part in text for line in part.splitlines()]
        # The default row layout renders the label and value in adjacent boxes.
        boxes = [s for s in slide.shapes if s.has_text_frame and s.text.strip()]
        for left, right in zip(boxes, boxes[1:], strict=False):
            if left.name == "Panel heading" and right.name == "Body":
                lines.append(f"{left.text}:{right.text}")
        issues = row["content_issues"]
        initial = len(issues)
        for shape in slide.shapes:
            if not shape.has_chart:
                continue
            try:
                chart = shape.chart
                for plot in chart.plots:
                    labels = [str(category.label) for category in plot.categories]
                    for series in plot.series:
                        values = series.values
                        if len(labels) != len(values):
                            continue
                        name = series.name or heading
                        suffix = re.search(r"[(（](%|万元|亿元|元|万|亿|人|台|件|次|天|小时)[)）]$", name)
                        unit = suffix[1] if suffix else ""
                        metric = name[: suffix.start()].strip() if suffix else name
                        if (
                            unit == "%"
                            and re.search(r"占比|份额|构成|share|breakdown", metric, re.I)
                            and not re.search(r"部分|前\d|top\s*\d|selected|partial", metric, re.I)
                            and all(v is not None for v in values)
                            and abs(sum(values) - 100) > 0.1
                        ):
                            issues.append(["invalid_share", round(sum(values), 4)])
                        for label, value in zip(labels, values, strict=True):
                            if value is not None:
                                fact = f"{label}{metric}" if _SCOPE.search(label) else f"{metric} {label}"
                                lines.append(f"{fact}:{value}{unit}")
            except (AttributeError, IndexError, KeyError, ValueError, TypeError, NotImplementedError):
                row["chart_check"] = "unsupported"
        checked = 0
        missing = []
        for line in dict.fromkeys(lines):
            if re.search(r"\{\{[^{}]{1,60}\}\}|\[(?:待填写|插入图片|insert title|placeholder)\]", line, re.I):
                issues.append(["placeholder"])
            match = _FACT.fullmatch(line)
            if not match:
                continue
            label, raw, unit = match.groups()
            value = Decimal(raw)
            key = (label.casefold(), unit)
            if key not in known or len(known[key]) != 1:
                missing.append(label)
            elif value not in known[key]:
                issues.append(["reference_mismatch", label, str(next(iter(known[key]))), raw])
            else:
                checked += 1
            if not _SCOPE.search(label) and not _SCOPE.search(heading):
                continue
            scope = "" if _SCOPE.search(label) else heading.casefold()
            prior, page = seen.setdefault((scope, key), (value, row["page"]))
            if page != row["page"] and prior != value:
                issues.append(["conflicting_value", label, page, str(prior), raw])
        row["evidence"] = {"matched": checked, "unverified": missing}
        row["score"] = max(0, row["score"] - 20 * (len(issues) - initial))
        row["text_length"] = sum(map(len, lines))
        row["has_title"] = bool(heading.strip())


WEIGHTS = {
    "accuracy": 20,
    "narrative": 15,
    "visual": 15,
    "layout": 15,
    "imagery": 10,
    "data": 10,
    "consistency": 10,
    "file": 5,
}


def score_deck(report):
    pages = report["pages"]
    scores = dict.fromkeys(WEIGHTS, 100)
    for page in pages:
        codes = {i[0] for i in page.get("issues", [])}
        content = {i[0] for i in page.get("content_issues", [])}
        if page.get("evidence", {}).get("unverified"):
            scores["accuracy"] = min(scores["accuracy"], 80)
        if page.get("chart_check") == "unsupported":
            scores["data"] = min(scores["data"], 75)
        if content & {"reference_mismatch", "placeholder", "invalid_dates", "reversed_dates", "conflicting_value"}:
            scores["accuracy"] = 0
        if content & {"item_count", "list_sequence"}:
            scores["narrative"] = 0
        if not page.get("has_title", True):
            scores["narrative"] = min(scores["narrative"], 75)
        if "small_text" in codes or page.get("text_length", 0) > 450:
            scores["visual"] = min(scores["visual"], 65)
        if codes & {"clipped", "outside", "overlap", "missing_text", "blank"}:
            scores["layout"] = 0
        elif "balance" in codes:
            scores["layout"] = min(scores["layout"], 80)
        if "low_resolution" in codes:
            scores["imagery"] = 50
        if "conflicting_value" in content:
            scores["consistency"] = 0
        if content & {"reference_mismatch", "conflicting_value", "invalid_share"}:
            scores["data"] = 0
        if "missing_notes" in codes:
            scores["file"] = 0
    if report.get("design_warnings"):
        scores["consistency"] = min(scores["consistency"], 70)
    if report.get("errors"):
        scores["file"] = 0
    for name, score in report.get("deck_review", {}).items():
        key = {"consistency": "consistency", "rhythm": "visual", "narrative": "narrative"}.get(name)
        if key:
            scores[key] = min(scores[key], score)
    report["dimensions"] = scores
    report["dimension_weights"] = WEIGHTS.copy()
    return round(sum(scores[k] * weight for k, weight in WEIGHTS.items()) / 100, 1)
