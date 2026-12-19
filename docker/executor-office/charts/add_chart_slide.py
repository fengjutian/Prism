#!/usr/bin/env python3
"""Add a native PowerPoint chart slide from the same JSON chart spec used by render_chart.py.

Usage:
    python3 add_chart_slide.py deck.pptx spec.json out.pptx [--title "标题"] [--layout 5]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck")
    parser.add_argument("spec")
    parser.add_argument("output")
    parser.add_argument("--title", default="")
    parser.add_argument("--layout", type=int, default=5)
    args = parser.parse_args(argv)

    try:
        from pptx import Presentation
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.util import Inches

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from render_chart import SpecError, validate_spec
    except ImportError as exc:  # pragma: no cover - depends on image contents
        print(f"missing dependency: {exc}", file=sys.stderr)
        return 1

    try:
        spec = validate_spec(json.loads(Path(args.spec).read_text(encoding="utf-8")))
    except (OSError, ValueError, SpecError) as exc:
        print(f"spec invalid: {exc}", file=sys.stderr)
        return 2
    chart_types = {
        "bar": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "stacked_bar": XL_CHART_TYPE.COLUMN_STACKED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "area": XL_CHART_TYPE.AREA,
        "pie": XL_CHART_TYPE.PIE,
    }
    chart_type = chart_types.get(spec["kind"])
    if chart_type is None:
        print(f"kind {spec['kind']!r} cannot be written as a native category chart", file=sys.stderr)
        return 2

    try:
        deck = Presentation(args.deck)
    except OSError as exc:
        print(f"cannot open deck: {exc}", file=sys.stderr)
        return 2
    layout_index = args.layout
    if not 0 <= layout_index < len(deck.slide_layouts):
        print("layout index out of range", file=sys.stderr)
        return 2
    slide = deck.slides.add_slide(deck.slide_layouts[layout_index])
    title = (args.title or spec.get("title") or "图表").strip()
    if slide.shapes.title is not None:
        slide.shapes.title.text = title
    data = CategoryChartData()
    data.categories = spec["categories"]
    for name in spec["series"]:
        data.add_series(name, spec["values"][name])
    frame = slide.shapes.add_chart(
        chart_type,
        Inches(1.0),
        Inches(1.6),
        Inches(11.3),
        Inches(4.8),
        data,
    )
    chart = frame.chart
    chart.has_title = True
    chart.chart_title.text_frame.text = title
    chart.has_legend = len(spec["series"]) > 1
    deck.save(args.output)
    print(json.dumps({"output": args.output, "slide_index": len(deck.slides), "kind": spec["kind"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
