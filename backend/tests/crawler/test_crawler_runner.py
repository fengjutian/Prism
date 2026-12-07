"""跑一次真实的本地子进程，确认页面壳没有把脚本参数接错。

不访问外网：起一个 127.0.0.1 的临时静态站，用 --allow-private 跑同一份
``scripts/crawl_site.py``，验证 manifest、文件计数和任务终态。
"""

from __future__ import annotations

import asyncio
import functools
import http.server
import json
import threading
import uuid
from pathlib import Path

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import CrawlJob
from app.services.crawler import runner


def test_runner_executes_script_and_records_counts(client, monkeypatch, tmp_path: Path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(
        '<html><head><title>Home</title></head><body><a href="/a.html">A</a></body></html>',
        encoding="utf-8",
    )
    (site / "a.html").write_text(
        '<html><head><title>A</title></head><body>Alpha</body></html>',
        encoding="utf-8",
    )
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    monkeypatch.setattr(settings, "crawler_data_dir", str(tmp_path / "crawls"))
    monkeypatch.setattr(settings, "crawler_allow_private", True)
    job_id = str(uuid.uuid4())
    output_dir = f"default/{job_id}"
    with SessionLocal() as db:
        db.add(
            CrawlJob(
                id=job_id,
                tenant_id="default",
                status="queued",
                seed_urls=[f"http://127.0.0.1:{server.server_address[1]}/"],
                max_depth=1,
                max_pages=5,
                delay_seconds=0,
                same_origin=True,
                respect_robots=False,
                output_dir=output_dir,
            )
        )
        db.commit()

    try:
        asyncio.run(runner.run_job(job_id))
    finally:
        server.shutdown()
        thread.join(timeout=5)

    with SessionLocal() as db:
        job = db.get(CrawlJob, job_id)
        assert job is not None
        assert job.status == "succeeded", job.error
        assert (job.saved_count, job.failed_count, job.skipped_count) == (2, 0, 0)
        assert job.returncode == 0
        target = tmp_path / "crawls" / output_dir
        records = [
            json.loads(line)
            for line in (target / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(records) == 2
        assert all(record["status"] == "saved" for record in records)
        assert (target / "run.log").is_file()
