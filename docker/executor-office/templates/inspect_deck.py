#!/usr/bin/env python3
"""Inspect a PPTX against the deck-authoring page budgets and print JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER

MAX_TITLE_CHARS = 20
MAX_BULLETS = 5
MAX_BULLET_CHARS = 25
MAX_TABLE_ROWS = 8
MAX_TABLE_COLUMNS = 6
DEFAULT_MIN_SLIDES = 8
DEFAULT_MAX_SLIDES = 12


def inspect_deck(path: Path) -> dict:
    presentation = Presentation(path)
    pages: list[dict] = []
    for index, slide in enumerate(presentation.slides, start=1):
        title = ""
        bullets: list[str] = []
        problems: list[str] = []
        notes = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
        notes_chars = len(notes.text.strip()) if notes is not None else 0
        has_chart = has_table = has_picture = False
        for shape in slide.shapes:
            if getattr(shape, "has_chart", False):
                has_chart = True
            if getattr(shape, "has_table", False):
                has_table = True
                if len(shape.table.rows) > MAX_TABLE_ROWS:
                    problems.append(f"table_rows>{MAX_TABLE_ROWS}")
                if len(shape.table.columns) > MAX_TABLE_COLUMNS:
                    problems.append(f"table_columns>{MAX_TABLE_COLUMNS}")
            if getattr(shape, "shape_type", None) == 13:
                has_picture = True
            if not getattr(shape, "has_text_frame", False):
                continue
            is_title = False
            if getattr(shape, "is_placeholder", False):
                try:
                    is_title = shape.placeholder_format.type in {
                        PP_PLACEHOLDER.TITLE,
                        PP_PLACEHOLDER.CENTER_TITLE,
                    }
                except Exception:
                    is_title = False
            for paragraph in shape.text_frame.paragraphs:
                text = "".join(run.text or "" for run in paragraph.runs).strip()
                if not text:
                    continue
                if is_title and not title:
                    title = text
                else:
                    bullets.append(text)
        if len(title) > MAX_TITLE_CHARS:
            problems.append(f"title>{MAX_TITLE_CHARS}")
        if len(bullets) > MAX_BULLETS:
            problems.append(f"bullets>{MAX_BULLETS}")
        if any(len(item) > MAX_BULLET_CHARS for item in bullets):
            problems.append(f"bullet>{MAX_BULLET_CHARS}")
        pages.append(
            {
                "index": index,
                "title": title,
                "notes_chars": notes_chars,
                "bullet_count": len(bullets),
                "has_chart": has_chart,
                "has_table": has_table,
                "has_picture": has_picture,
                "problems": problems,
            }
        )
    over_budget_pages = [page["index"] for page in pages if page["problems"]]
    result = {
        "slide_count": len(pages),
        "within_page_budget": DEFAULT_MIN_SLIDES <= len(pages) <= DEFAULT_MAX_SLIDES,
        "over_budget_pages": over_budget_pages,
        "missing_notes_pages": [page["index"] for page in pages if not page["notes_chars"]],
        "pages": pages,
    }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pptx")
    args = parser.parse_args(argv)
    path = Path(args.pptx)
    if not path.is_file():
        print(f"file not found: {path}", file=sys.stderr)
        return 2
    try:
        result = inspect_deck(path)
    except Exception as exc:  # noqa: BLE001 - CLI reports a readable error
        print(f"inspect failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
