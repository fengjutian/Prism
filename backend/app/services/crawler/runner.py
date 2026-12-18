"""网页爬虫任务执行器。

页面层不重新实现抓取，只把参数交给 ``scripts/crawl_site.py``：

- 子进程的 stdout/stderr 落到任务目录的 ``run.log``；
- 进度/结果从脚本写的 ``manifest.jsonl`` 读取，不在数据库里复制页面记录；
- 输出目录只能是 ``CRAWLER_DATA_DIR/<tenant>/<job_id>``，不接受任意路径；
- 任务超时或取消时 terminate 子进程，已写出的文件保留。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import update

from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.models.entities import CrawlJob, now_utc

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

_LOG_FILE = "run.log"
_MANIFEST_FILE = "manifest.jsonl"
_ACTIVE: dict[str, asyncio.subprocess.Process] = {}
_TASKS: set[asyncio.Task[None]] = set()


def data_root() -> Path:
    configured = (settings.crawler_data_dir or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[3] / "data" / "crawls"


def script_path() -> Path:
    configured = (settings.crawler_script_path or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[4] / "scripts" / "crawl_site.py"


def ensure_available() -> None:
    if not script_path().is_file():
        raise RuntimeError(f"爬虫脚本不存在：{script_path()}")


def job_dir(job: CrawlJob) -> Path:
    root = data_root().resolve()
    relative = (job.output_dir or f"{job.tenant_id}/{job.id}").strip("/")
    target = (root / relative).resolve()
    if target != root and root not in target.parents:
        raise RuntimeError("爬虫输出目录越界")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _counts(target: Path) -> tuple[int, int, int]:
    saved = failed = skipped = 0
    manifest = target / _MANIFEST_FILE
    if not manifest.is_file():
        return saved, failed, skipped
    try:
        lines = manifest.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return saved, failed, skipped
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        status = record.get("status") if isinstance(record, dict) else None
        if status == "saved":
            saved += 1
        elif status == "failed":
            failed += 1
        elif status == "skipped":
            skipped += 1
    return saved, failed, skipped


def read_counts(job: CrawlJob) -> tuple[int, int, int]:
    try:
        return _counts(job_dir(job))
    except (OSError, RuntimeError):
        return job.saved_count, job.failed_count, job.skipped_count


def read_log(job: CrawlJob) -> str:
    try:
        target = job_dir(job)
    except (OSError, RuntimeError):
        return ""
    log = target / _LOG_FILE
    if not log.is_file():
        return ""
    try:
        text = log.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = text.splitlines()
    limit = max(1, int(settings.crawler_log_tail_lines))
    return "\n".join(lines[-limit:])[-200_000:]


def read_pages(job: CrawlJob) -> list[dict[str, Any]]:
    """读取 manifest，按 URL 去重后返回每页的抓取结果。"""
    try:
        target = job_dir(job)
    except (OSError, RuntimeError):
        return []
    manifest = target / _MANIFEST_FILE
    if not manifest.is_file():
        return []
    try:
        lines = manifest.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    records: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        url = str(record.get("canonical_url") or record.get("url") or "")
        if not url:
            continue
        if url not in records:
            order.append(url)
        records[url] = record
    pages: list[dict[str, Any]] = []
    for url in order[:2000]:
        record = records[url]
        pages.append(
            {
                "url": url,
                "final_url": str(record.get("final_url") or ""),
                "status": str(record.get("status") or ""),
                "title": str(record.get("title") or ""),
                "http_status": int(record.get("http_status") or 0),
                "error": str(record.get("error") or ""),
                "depth": int(record.get("depth") or 0),
                "html_path": str(record.get("html_path") or ""),
                "text_path": str(record.get("text_path") or ""),
            }
        )
    return pages


def list_files(job: CrawlJob) -> list[dict[str, Any]]:
    try:
        target = job_dir(job)
    except (OSError, RuntimeError):
        return []
    items: list[dict[str, Any]] = []
    try:
        candidates = sorted(target.rglob("*"))
    except OSError:
        return []
    for path in candidates:
        if not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "path": path.relative_to(target).as_posix(),
                "size": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
            }
        )
        if len(items) >= 2000:
            break
    return items


def resolve_file(job: CrawlJob, relative: str) -> Path:
    try:
        target = job_dir(job).resolve()
    except (OSError, RuntimeError) as exc:
        raise FileNotFoundError("爬虫任务目录不存在") from exc
    raw = (relative or "").replace("\\", "/").strip("/")
    parts = [part for part in raw.split("/") if part]
    if not parts or any(part in {".", ".."} for part in parts):
        raise FileNotFoundError("文件不存在")
    candidate = (target / Path(*parts)).resolve()
    if target not in candidate.parents or not candidate.is_file():
        raise FileNotFoundError("文件不存在")
    return candidate


def _command(job: CrawlJob, target: Path) -> list[str]:
    command = [
        sys.executable,
        str(script_path()),
        *[str(url) for url in (job.seed_urls or [])],
        "--out",
        str(target),
        "--max-depth",
        str(job.max_depth),
        "--max-pages",
        str(job.max_pages),
        "--delay",
        str(job.delay_seconds),
        "--format",
        "both",
    ]
    if not job.same_origin:
        command.append("--no-same-origin")
    if not job.respect_robots:
        command.append("--no-robots")
    if settings.crawler_allow_private:
        command.append("--allow-private")
    return command


async def run_job(job_id: str) -> None:
    with SessionLocal() as db:
        job = db.get(CrawlJob, job_id)
        if job is None or job.status != STATUS_QUEUED:
            return
        if job.cancel_requested:
            job.status = STATUS_CANCELLED
            job.error = "已取消"
            job.finished_at = now_utc()
            db.commit()
            return
        job.status = STATUS_RUNNING
        job.started_at = now_utc()
        job.error = ""
        tenant_id = job.tenant_id
        timeout = max(1, int(settings.crawler_job_timeout_seconds))
        try:
            target = job_dir(job)
            command = _command(job, target)
        except Exception as exc:  # noqa: BLE001 - 输出目录不可用时别把任务卡在 running
            job.status = STATUS_FAILED
            job.error = f"准备输出目录失败：{exc}"[:1000]
            job.finished_at = now_utc()
            db.commit()
            return
        db.commit()

    token = set_tenant(tenant_id)
    log_handle = None
    process: asyncio.subprocess.Process | None = None
    returncode: int | None = None
    timed_out = False
    error = ""
    try:
        target.mkdir(parents=True, exist_ok=True)
        log_handle = (target / _LOG_FILE).open("ab")
        log_handle.write(("$ " + " ".join(command) + "\n").encode("utf-8"))
        log_handle.flush()
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(script_path().parent.parent),
            env=env,
            stdout=log_handle,
            stderr=asyncio.subprocess.STDOUT,
        )
        _ACTIVE[job_id] = process
        try:
            returncode = await asyncio.wait_for(process.wait(), timeout=timeout)
        except TimeoutError:
            timed_out = True
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
            returncode = await process.wait()
    except Exception as exc:  # noqa: BLE001 - 子进程起不来时把原因写回任务
        error = str(exc)[:1000]
    finally:
        _ACTIVE.pop(job_id, None)
        if log_handle is not None:
            log_handle.close()

    final_token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            job = db.get(CrawlJob, job_id)
            if job is None:
                return
            saved, failed, skipped = read_counts(job)
            job.saved_count = saved
            job.failed_count = failed
            job.skipped_count = skipped
            job.returncode = returncode
            if job.cancel_requested:
                job.status = STATUS_CANCELLED
                job.error = "已取消"
            elif timed_out:
                job.status = STATUS_FAILED
                job.error = f"任务超时（{timeout} 秒）"
            elif error:
                job.status = STATUS_FAILED
                job.error = error
            elif returncode == 0:
                job.status = STATUS_SUCCEEDED
                job.error = ""
            else:
                job.status = STATUS_FAILED
                job.error = f"爬虫进程退出码 {returncode}"
            job.finished_at = now_utc()
            db.commit()
    finally:
        reset_tenant(final_token)
        reset_tenant(token)


def start_job(job_id: str) -> None:
    task = asyncio.create_task(run_job(job_id))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def terminate(job_id: str) -> None:
    process = _ACTIVE.get(job_id)
    if process is not None and process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.terminate()


def recover_interrupted() -> int:
    """服务重启后，内存里的子进程已经没了；把 queued/running 标成失败。"""
    with SessionLocal() as db:
        result = db.execute(
            update(CrawlJob)
            .where(CrawlJob.status.in_((STATUS_QUEUED, STATUS_RUNNING)))
            .values(
                status=STATUS_FAILED,
                error="服务重启，任务中断",
                finished_at=now_utc(),
            )
        )
        db.commit()
        return int(affected_rows(result) or 0)
