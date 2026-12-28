"""Exercise the secure coding CLI with synthetic input only."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class SecurityCliTests(unittest.TestCase):
    def test_security_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.py"
            for source, status in [
                ("password = get_secret()", 0),
                ('password = "dummy-value"', 1),
                ("def broken(", 2),
                (None, 2),
            ]:
                with self.subTest(source=source):
                    if source is None:
                        path.unlink()
                    else:
                        path.write_text(source, encoding="utf-8")
                    result = subprocess.run(
                        [
                            sys.executable,
                            str(Path(__file__).with_name("check_security.py")),
                            "--json",
                            str(path),
                        ],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, status, result.stderr)
                    self.assertNotIn("dummy-value", result.stdout + result.stderr)
                    if source is not None:
                        report = json.loads(result.stdout)
                        self.assertEqual(report["complete"], status != 2)
                        if status == 1:
                            self.assertEqual(report["findings"][0]["rule"], "S105")
