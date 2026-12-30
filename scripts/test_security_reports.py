"""Integration tests for optional security report inputs."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class SecurityReportTests(unittest.TestCase):
    def test_merge_and_partial_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            code = root / "clean.py"
            code.write_text("x = 1", encoding="utf8")
            config = root / ".npmrc"
            config.write_text(
                "# strict-ssl=false\nstrict-ssl = false\n_token=private-value",
                encoding="utf8",
            )
            pip = root / "pip.json"
            npm = root / "npm.json"
            counts = {"info": 0, "low": 0, "moderate": 1, "high": 1, "critical": 0, "total": 2}
            npm.write_text(
                json.dumps(
                    {"auditReportVersion": 2, "metadata": {"vulnerabilities": counts}}
                ),
                encoding="utf8",
            )
            packages = [{"name": "private-value", "vulns": [{"id": "example"}]}]
            for status in (1, 2):
                if status == 2:
                    packages.append({"name": "example", "skip_reason": "private-value"})
                    npm.write_text("private-value", encoding="utf8")
                pip.write_text(json.dumps({"dependencies": packages}), encoding="utf8")
                result = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).with_name("check_security.py")),
                        "--json",
                        str(code),
                        "--npmrc",
                        str(config),
                        "--pip-report",
                        str(pip),
                        "--npm-report",
                        str(npm),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertNotIn("private-value", result.stdout + result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["complete"], status == 1)
                items = {item["rule"]: item for item in report["findings"]}
                self.assertEqual(len(report["findings"]), len(items))
                self.assertEqual(items["NPMRC001"]["row"], 2)
                self.assertEqual(items["PIP001"]["count"], 1)
                if status == 1:
                    self.assertEqual(items["NPM001"]["count"], 2)
                else:
                    self.assertEqual(len(report["errors"]), 2)
                    self.assertNotIn("NPM001", items)
