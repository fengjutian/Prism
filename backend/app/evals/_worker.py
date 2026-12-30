"""Run a suite in a fresh process so settings and database pools are isolated."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.db.session import SessionLocal, engine
from app.evals.runner import load_suite, run_suite
from app.main import app
from app.services.identity.api_keys import ApiKeyService

#: 与入口约定同一个环境变量名：调用方指定的评测库路径。
DATABASE_PATH_ENV = "PRISM_EVAL_DATABASE_PATH"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.evals", description="运行评测套件")
    parser.add_argument(
        "--suite",
        required=True,
        action="append",
        metavar="PATH",
        help="套件 JSON 路径，可重复传入多个",
    )
    parser.add_argument("--json", dest="json_path", help="把报告写成 JSON 文件")
    parser.add_argument("--quiet", action="store_true", help="只输出结论")
    args = parser.parse_args(argv)

    suites = [load_suite(path) for path in args.suite]

    reports = []
    with TestClient(app) as client:
        with SessionLocal() as db:
            key, raw = ApiKeyService(db).create(name=f"eval-{uuid4().hex[:8]}", role="admin")
            key_id = key.id
        try:
            client.headers["Authorization"] = f"Bearer {raw}"

            for suite in suites:
                report = run_suite(client, suite)
                reports.append(report)
                if args.quiet:
                    continue
                print(
                    f"\n[{report.suite}] {report.passed}/{len(report.results)} 通过，"
                    f"耗时 {report.duration_ms:.0f}ms"
                )
                for result in report.results:
                    print(f"  {'PASS' if result.passed else 'FAIL'}  {result.name}  ({result.duration_ms:.0f}ms)")
                    for failure in result.failures:
                        print(f"        - {failure}")

        finally:
            client.headers.pop("Authorization", None)
            with SessionLocal() as db:
                db.delete(ApiKeyService(db).get(key_id))
                db.commit()

    if args.json_path:
        Path(args.json_path).write_text(
            json.dumps([report.to_dict() for report in reports], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if not args.quiet:
            print(f"\n报告已写入 {args.json_path}")

    failed = sum(report.failed for report in reports)
    if args.quiet:
        total = sum(len(report.results) for report in reports)
        print(f"{total - failed}/{total} 通过")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    # 入口约定：argv[1] 是工作目录，评测库固定叫 <目录>/eval.db。
    # 调用方指定过 PRISM_EVAL_DATABASE_PATH 时，库在别处（跑完留在原地可查），
    # 这时按环境变量校验，而不是按目录推。
    directory = Path(sys.argv.pop(1))
    requested = os.environ.get(DATABASE_PATH_ENV, "").strip()
    expected = Path(requested).resolve() if requested else directory / "eval.db"
    if (
        engine.url.get_backend_name() != "sqlite"
        or engine.url.database != expected.as_posix()
        or expected.exists()
    ):
        sys.exit("Expected a new isolated SQLite database")
    sys.exit(main())
