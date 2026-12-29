"""Compare translation gaps without executing code from the baseline."""

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ref = os.environ.get("I18N_BASE") or "HEAD"
    if ref == "0" * 40:
        ref = "HEAD^"
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "base.zip"
        # 渠道网关已经从 gateway/src 迁到 packages/gateway/src；比较基线时
        # 兼容迁移前后的两个位置，只归档该 ref 里真实存在的那个。
        paths = ["frontend/src", "backend/app"]
        # 渠道网关已经从 gateway/src 迁到 packages/gateway/src；比较基线时
        # 兼容迁移前后的两个位置，只归档该 ref 里真实存在的那个。
        # prism-tools 也要归档：它的报错文案同样面向用户，基线得扫同一片源码，
        # 否则「实现搬进 prism」会被误判成新增未翻译文案。
        for candidate in ("gateway/src", "packages/gateway/src", "packages/prism-tools/src"):
            probe = subprocess.run(
                ["git", "cat-file", "-e", f"{ref}:{candidate}"],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if probe.returncode == 0:
                paths.append(candidate)
        subprocess.run(
            [
                "git",
                "archive",
                "--format=zip",
                "-o",
                str(archive),
                ref,
                *paths,
            ],
            cwd=ROOT,
            check=True,
        )
        with zipfile.ZipFile(archive) as snapshot:
            snapshot.extractall(tmp)
        env = dict(os.environ, I18N_BASE_DIR=tmp)
        frontend = subprocess.run(
            ["node", "scripts/check-i18n.mjs"], cwd=ROOT / "frontend", env=env
        )
        backend = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests/platform/test_i18n.py"],
            cwd=ROOT / "backend",
            env=env,
        )
        return frontend.returncode or backend.returncode


if __name__ == "__main__":
    sys.exit(main())
