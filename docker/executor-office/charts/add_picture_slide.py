#!/usr/bin/env python3
"""Append a picture slide (e.g. chart-authoring PNG) to an existing PPTX."""

from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

_load_pptx = partial(import_module, "pptx")
_load_util = partial(import_module, "pptx.util")



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck")
    parser.add_argument("image")
    parser.add_argument("output")
    parser.add_argument("--title", default="")
    parser.add_argument("--caption", default="")
    parser.add_argument("--layout", type=int, default=5)
    args = parser.parse_args(argv)

    try:
        Presentation = _load_pptx().Presentation
        Inches = _load_util().Inches
    except ImportError as exc:  # pragma: no cover
        print(f"missing dependency: {exc}", file=sys.stderr)
        return 1

    image_path = Path(args.image)
    if not image_path.is_file():
        print(f"image not found: {image_path}", file=sys.stderr)
        return 2
    try:
        deck = Presentation(args.deck)
    except OSError as exc:
        print(f"cannot open deck: {exc}", file=sys.stderr)
        return 2
    if not 0 <= args.layout < len(deck.slide_layouts):
        print("layout index out of range", file=sys.stderr)
        return 2

    slide = deck.slides.add_slide(deck.slide_layouts[args.layout])
    if slide.shapes.title is not None:
        slide.shapes.title.text = (args.title or "图表").strip()
    slide.shapes.add_picture(
        str(image_path),
        Inches(1.0),
        Inches(1.6),
        width=Inches(11.3),
    )
    if args.caption.strip():
        box = slide.shapes.add_textbox(Inches(1.0), Inches(6.3), Inches(11.3), Inches(0.6))
        box.text_frame.text = args.caption.strip()
    deck.save(args.output)
    print(json.dumps({"output": args.output, "slide_index": len(deck.slides)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
