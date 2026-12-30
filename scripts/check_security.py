"""Local secure coding checks. See docs/features/operations/security-center.md."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CREDENTIAL = ("high", "Review the credential and move real secrets to a secret store.")
RULES = {
    "S105": CREDENTIAL,
    "S106": CREDENTIAL,
    "S107": CREDENTIAL,
    "S103": ("medium", "Restrict file permissions."),
    "S501": ("high", "Enable TLS certificate verification."),
    "S113": ("medium", "Set an explicit request timeout."),
}
AUDIT = ("review", "Review the dependency report and test available upgrades.")


def read_audit(source, path):
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(report, dict) or "error" in report:
        raise ValueError
    if source == "npm":
        if report["auditReportVersion"] != 2:
            raise ValueError
        counts = report["metadata"]["vulnerabilities"]
        levels = ["info", "low", "moderate", "high", "critical"]
        if any(type(counts[k]) is not int or counts[k] < 0 for k in levels + ["total"]):
            raise ValueError
        if sum(counts[k] for k in levels) != counts["total"]:
            raise ValueError
        return counts["total"], False

    dependencies = report["dependencies"]
    if not isinstance(dependencies, list):
        raise ValueError
    skipped = False
    total = 0
    for package in dependencies:
        if not isinstance(package, dict) or not isinstance(package.get("name"), str):
            raise ValueError
        if "skip_reason" in package:
            skipped = True
            continue
        if not isinstance(package["vulns"], list):
            raise ValueError
        total += len(package["vulns"])
    return total, skipped


def check_security(
    paths: list[str], as_json: bool, *, npmrc=None, pip_report=None, npm_report=None
) -> int:
    findings = []
    errors = []
    sources = ["ruff"]
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                "--isolated",
                "--no-cache",
                "--target-version",
                "py312",
                "--select",
                ",".join(RULES),
                "--output-format",
                "json",
                "--",
                *paths,
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if result.returncode not in (0, 1) or result.stderr.strip():
            errors.append("ruff: check incomplete")
        rows = json.loads(result.stdout)
        if not isinstance(rows, list) or (result.returncode == 1 and not rows):
            raise ValueError
        for row in rows:
            rule = row["code"]
            if rule not in RULES:
                errors.append("ruff: source could not be checked")
                continue
            priority, advice = RULES[rule]
            findings.append(
                {
                    "path": row["filename"],
                    "row": row["location"]["row"],
                    "column": row["location"]["column"],
                    "rule": rule,
                    "priority": priority,
                    "advice": advice,
                }
            )
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        errors.append("ruff: unavailable or invalid output")

    if npmrc is not None:
        sources.append("npmrc")
        try:
            lines = npmrc.read_text(encoding="utf-8-sig").splitlines()
            for number, line in enumerate(lines, 1):
                if re.fullmatch(
                    r"""\s*strict-ssl\s*=\s*(false|"false"|'false')\s*([#;].*)?""",
                    line,
                    re.I,
                ):
                    findings.append(
                        {
                            "path": str(npmrc),
                            "row": number,
                            "column": 1,
                            "rule": "NPMRC001",
                            "priority": "high",
                            "advice": "Enable strict-ssl and configure trusted CAs.",
                        }
                    )
        except (OSError, UnicodeError):
            errors.append("npmrc: unreadable file")

    for source, path in (("pip", pip_report), ("npm", npm_report)):
        if path is None:
            continue
        sources.append(source)
        try:
            count, skipped = read_audit(source, path)
            if skipped:
                errors.append("pip: skipped dependencies")
            if count:
                findings.append(
                    {
                        "path": str(path),
                        "rule": source.upper() + "001",
                        "count": count,
                        "priority": AUDIT[0],
                        "advice": AUDIT[1],
                    }
                )
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            errors.append(f"{source}: unreadable or invalid audit report")

    if as_json:
        print(
            json.dumps(
                {
                    "complete": not errors,
                    "sources": sources,
                    "errors": errors,
                    "findings": findings,
                }
            )
        )
    else:
        print("Sources:", ", ".join(sources))
        for item in findings:
            location = (
                ":{row}:{column}".format(**item)
                if "row" in item
                else f" ({item['count']})"
            )
            print(
                f"{item['path']}{location} {item['rule']} [{item['priority']}] {item['advice']}"
            )
        for error in errors:
            print(error, file=sys.stderr)
        print(f"{len(findings)} diagnostics. Complete: {not errors}")
    return 2 if errors else int(bool(findings))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--npmrc", type=Path)
    parser.add_argument("--pip-report", type=Path)
    parser.add_argument("--npm-report", type=Path)
    parser.add_argument("paths", nargs="*", default=[str(ROOT / "backend/app")])
    args = parser.parse_args()
    sys.exit(
        check_security(
            args.paths,
            args.json,
            npmrc=args.npmrc,
            pip_report=args.pip_report,
            npm_report=args.npm_report,
        )
    )
