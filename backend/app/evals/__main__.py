"""命令行入口。

    python -m app.evals --suite evals/baseline.json
    python -m app.evals --suite evals/baseline.json --suite evals/tools.json --json report.json

默认在临时目录里建一个**全新的** SQLite 库跑评测，跑完即弃——评测不该留下状态。
需要事后查库的场景（CI 的 reliability 作业要核对 `tool_invocations` 里的拒绝记录）
用环境变量 `PRISM_EVAL_DATABASE_PATH` 指定库路径：仍然是全新库（目标文件已存在就拒绝跑），
但跑完留在原地可查。

退出码：全部通过 0，有失败 1。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

#: 调用方指定的评测库路径。空 = 用临时目录。
DATABASE_PATH_ENV = "PRISM_EVAL_DATABASE_PATH"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    with TemporaryDirectory(prefix="prism-eval-") as directory:
        root = Path(directory)
        # 调用方指定的路径解析成绝对路径：评测子进程的工作目录可能与这里不同，
        # 相对路径会在两边指向不同的文件。
        requested = os.environ.get(DATABASE_PATH_ENV, "").strip()
        database = Path(requested).resolve() if requested else root / "eval.db"
        env = dict(
            os.environ,
            DATABASE_URL="sqlite:///" + database.as_posix(),
            DATABASE_PATH_ENV=str(database),
            WORKSPACE_DATABASE_URL="",
            ARTIFACT_DIR=str(root / "artifacts"),
            LOCAL_MODEL_CATALOG_PATH=str(root / "catalog.sqlite3"),
            CRON_ENABLED="false",
            KNOWLED_INDEX_ENABLED="false",
            KNOWLEDGE_GRAPH_ENABLED="false",
        )
        return subprocess.run(
            [sys.executable, "-m", "app.evals._worker", directory, *args], env=env, check=False
        ).returncode


if __name__ == "__main__":
    sys.exit(main())
