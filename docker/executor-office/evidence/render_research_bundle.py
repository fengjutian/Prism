#!/usr/bin/env python3
"""Render the four research deliverables from the researched markdown/JSON inputs.

Inputs:
    --report /workspace/research/report.md
    --summary /workspace/research/summary.md
    --methodology /workspace/research/methodology.md
    --evidence /workspace/research/evidence.json
    --out /workspace/output

Outputs (fixed names):
    report.docx / evidence.xlsx / summary.docx / methodology.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

from docx import Document
from render_evidence import EvidenceError, render, validate_evidence

_load_docx = partial(import_module, "docx")
_load_openpyxl = partial(import_module, "openpyxl")


_NUMBERED = re.compile(r"^\d+\.\s+")


def _add_markdown(document, text: str) -> None:
    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            level = min(6, len(stripped) - len(stripped.lstrip("#")))
            document.add_heading(stripped[level:].strip(), level=level)
        elif stripped.startswith(("- ", "* ")):
            document.add_paragraph(stripped[2:].strip(), style="List Bullet")
        elif _NUMBERED.match(stripped):
            document.add_paragraph(_NUMBERED.sub("", stripped), style="List Number")
        else:
            document.add_paragraph(stripped)


def _write_docx(source: Path, target: Path) -> None:
    document = Document()
    _add_markdown(document, source.read_text(encoding="utf-8-sig"))
    document.save(target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True)
    parser.add_argument("--summary", required=True)
    parser.add_argument("--methodology", required=True)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    report = Path(args.report)
    summary = Path(args.summary)
    methodology = Path(args.methodology)
    evidence = Path(args.evidence)
    output = Path(args.out)
    for path in (report, summary, methodology, evidence):
        if not path.is_file():
            print(f"missing input: {path}", file=sys.stderr)
            return 2
    output.mkdir(parents=True, exist_ok=True)

    try:
        _load_docx().Document
        _load_openpyxl().Workbook
    except ImportError as exc:  # pragma: no cover
        print(f"missing dependency: {exc}", file=sys.stderr)
        return 1

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        evidence_data = validate_evidence(json.loads(evidence.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, EvidenceError) as exc:
        print(f"evidence invalid: {exc}", file=sys.stderr)
        return 2

    report_docx = output / "report.docx"
    summary_docx = output / "summary.docx"
    evidence_xlsx = output / "evidence.xlsx"
    methodology_md = output / "methodology.md"
    _write_docx(report, report_docx)
    _write_docx(summary, summary_docx)
    render(evidence_data, evidence_xlsx)
    methodology_md.write_text(methodology.read_text(encoding="utf-8-sig"), encoding="utf-8")
    print(
        json.dumps(
            {
                "outputs": {
                    "report": str(report_docx),
                    "evidence": str(evidence_xlsx),
                    "summary": str(summary_docx),
                    "methodology": str(methodology_md),
                }
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
