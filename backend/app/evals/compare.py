"""Compare two app.evals --json reports without loading the application or any model."""

import argparse
import json
import math
import sys
from pathlib import Path


def _index(report):
    suites = set()
    cases = {}
    if not isinstance(report, list) or not report:
        raise ValueError("Expected a non-empty report")
    for suite in report:
        name, results = suite["suite"], suite["results"]
        if not isinstance(name, str) or not name.strip() or name in suites:
            raise ValueError("Invalid or duplicate suite")
        suites.add(name)
        if not isinstance(results, list) or not results or suite["total"] != len(results):
            raise ValueError("Incomplete suite")
        passed = 0
        for row in results:
            case = row["name"]
            key = (name, case)
            if not isinstance(case, str) or not case.strip() or key in cases:
                raise ValueError("Invalid or duplicate case")
            if not isinstance(row["passed"], bool) or not row["run_id"]:
                raise ValueError("Missing case verdict or run ID")
            for metric in ("latency_ms", "cost_usd"):
                value = row.get(metric)
                if value is not None and (
                    type(value) not in (int, float) or not math.isfinite(value) or value < 0
                ):
                    raise ValueError("Invalid measurement")
            cases[key] = row
            passed += row["passed"]
        if (passed, len(results) - passed) != (suite["passed"], suite["failed"]):
            raise ValueError("Inconsistent totals")
    return cases


def compare_reports(baseline, candidate):
    before, after = _index(baseline), _index(candidate)
    common = before.keys() & after.keys()
    failed = sorted(k for k, row in after.items() if not row["passed"])
    missing = sorted(before.keys() - after.keys())
    metrics = {}
    for field in ("latency_ms", "cost_usd"):
        paired = sorted(k for k in common if before[k].get(field) is not None and after[k].get(field) is not None)
        values = []
        for source in (before, after):
            samples = sorted(source[k][field] for k in paired)
            if not samples:
                values.append(None)
            elif field == "latency_ms":
                values.append(samples[math.ceil(0.95 * len(samples)) - 1])
            else:
                values.append(math.fsum(samples))
        metrics["p95_latency_ms" if field == "latency_ms" else "cost_usd"] = {
            "pairs": len(paired),
            "before": values[0],
            "after": values[1],
            "delta": values[1] - values[0] if paired else None,
        }
    return {
        "gate": not failed and not missing,
        "matched": len(common),
        "added": sorted(after.keys() - before.keys()),
        "missing": missing,
        "failed": failed,
        "regressed": [k for k in failed if k in common and before[k]["passed"]],
        "fixed": sorted(k for k in common if not before[k]["passed"] and after[k]["passed"]),
        "metrics": metrics,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        result = compare_reports(
            *(json.loads(p.read_text(encoding="utf-8")) for p in (args.baseline, args.candidate))
        )
    except (OSError, KeyError, ValueError, TypeError, OverflowError) as exc:
        print(f"Invalid evaluation report: {exc}", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(result, indent=2, allow_nan=False))
    sys.exit(0 if result["gate"] else 1)
