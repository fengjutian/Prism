"""Machine-readable reports for CI artifacts and AI analysis."""

from __future__ import annotations

import json
from pathlib import Path

from .model import GateSummary


def write_json_report(summary: GateSummary, destination: Path) -> None:
    """Write a deterministic UTF-8 JSON report, creating parent directories."""

    payload = {
        "schema_version": 1,
        "passed": summary.exit_code == 0,
        "total": len(summary.results),
        "failed": len(summary.failed),
        "results": [
            {
                "name": result.name,
                "argv": list(result.argv),
                "cwd": result.cwd,
                "returncode": result.returncode,
                "passed": result.passed,
                "elapsed_seconds": round(result.elapsed_seconds, 3),
                "error": result.error,
            }
            for result in summary.results
        ],
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
