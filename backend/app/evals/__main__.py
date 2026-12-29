"""命令行入口。

    python -m app.evals --suite evals/baseline.json
    python -m app.evals --suite evals/baseline.json --suite evals/tools.json --json report.json

退出码：全部通过 0，有失败 1。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    with TemporaryDirectory(prefix="prism-eval-") as directory:
        root = Path(directory)
        env = dict(
            os.environ,
            DATABASE_URL="sqlite:///" + (root / "eval.db").as_posix(),
            WORKSPACE_DATABASE_URL="",
            ARTIFACT_DIR=str(root / "artifacts"),
            LOCAL_MODEL_CATALOG_PATH=str(root / "catalog.sqlite3"),
            CRON_ENABLED="false",
            KNOWLEDGE_INDEX_ENABLED="false",
            KNOWLEDGE_GRAPH_ENABLED="false",
        )
        return subprocess.run(
            [sys.executable, "-m", "app.evals._worker", directory, *args], env=env, check=False
        ).returncode


if __name__ == "__main__":
    sys.exit(main())
