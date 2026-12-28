"""Local Python secure coding checks. Run with the backend development interpreter.

python scripts/check_security.py [--json] [PATH ...]
Defaults to backend/app. Exit 0 means no policy violations, 1 means review
required, 2 means incomplete checks. Findings do not establish exploitability.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Embedded credentials, permissive file modes, TLS verification, HTTP timeouts.
RULES = "S105,S106,S107,S103,S501,S113"


def check_security(paths: list[str], as_json: bool) -> int:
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
            RULES,
            "--output-format",
            "json",
            "--",
            *paths,
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode not in (0, 1) or result.stderr.strip():
        print("Check incomplete. Verify paths and Ruff installation.", file=sys.stderr)
        return 2

    # Omit source snippets and diagnostic messages that may contain secrets.
    findings = [
        {"path": row["filename"], **row["location"], "rule": row["code"]}
        for row in json.loads(result.stdout)
    ]
    incomplete = any(item["rule"] not in RULES.split(",") for item in findings)
    if as_json:
        print(json.dumps({"complete": not incomplete, "findings": findings}))
    else:
        for item in findings:
            print("{path}:{row}:{column} {rule}".format(**item))
        print(f"{len(findings)} diagnostics. Complete: {not incomplete}")
    return 2 if incomplete else int(bool(findings))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("paths", nargs="*", default=[str(ROOT / "backend/app")])
    args = parser.parse_args()
    sys.exit(check_security(args.paths, args.json))
