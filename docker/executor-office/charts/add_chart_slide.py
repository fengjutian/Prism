#!/usr/bin/env python3
"""Add a native PowerPoint chart slide from the same JSON chart spec used by render_chart.py.

Usage:
    python3 add_chart_slide.py deck.pptx spec.json out.pptx [--title "标题"] [--layout 5]
"""

from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

_load_pptx = partial(import_module, "pptx")
_load_data = partial(import_module, "pptx.chart.data")
_load_chart = partial(import_module, "pptx.enum.chart")
_load_util = partial(import_module, "pptx.util")
_load_render_chart = partial(import_module, "render_chart")



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck")
    parser.add_argument("spec")
    parser.add_argument("output")
    parser.add_argument("--title", default="")
    parser.add_argument("--layout", type=int, default=5)
    args = parser.parse_args(argv)

    try:
        Presentation = _load_pptx().Presentation
        CategoryChartData = _load_data().CategoryChartData
        XL_CHART_TYPE = _load_chart().XL_CHART_TYPE
        Inches = _load_util().Inches

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        SpecError = _load_render_chart().SpecError
        validate_spec = _load_render_chart().validate_spec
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
