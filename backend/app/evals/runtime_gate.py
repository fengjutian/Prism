"""Check the deterministic runtime manifest against pytest's JUnit report."""

import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[2] / "evals" / "runtime-gate.txt"


def verify(manifest: list[str], report: ET.Element) -> list[str]:
    expected = set(manifest)
    if len(expected) != len(manifest) or len(expected) < 60 or not all(expected):
        raise ValueError("Expected at least 60 unique runtime test IDs")
    seen: Counter[str] = Counter()
    unsuccessful = set()
    for row in report.iter("testcase"):
        module = row.attrib["classname"].replace(".", "/")
        node = f"{module}.py::{row.attrib['name']}"
        seen[node] += 1
        if any(child.tag in {"failure", "error", "skipped"} for child in row):
            unsuccessful.add(node)
    problems = {
        "missing": expected - seen.keys(),
        "unexpected": seen.keys() - expected,
        "duplicate": {node for node, count in seen.items() if count != 1},
        "failed or skipped": unsuccessful,
    }
    errors = [f"{label}: {node}" for label, nodes in problems.items() for node in sorted(nodes)]
    if errors:
        raise ValueError("\n".join(errors))
    counts = Counter(node.split("::")[0] for node in expected)
    return [f"### Runtime reliability — {len(expected)} passed"] + [
        f"- `{module}` — {count}" for module, count in sorted(counts.items())
    ]


if __name__ == "__main__":
    try:
        lines = verify(MANIFEST.read_text(encoding="utf-8").splitlines(), ET.parse(sys.argv[1]).getroot())
    except (KeyError, OSError, ValueError, ET.ParseError) as error:
        raise SystemExit(f"Runtime gate failed: {error}") from error
    print("\n".join(lines))
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as output:
            print("\n".join(lines), file=output)
