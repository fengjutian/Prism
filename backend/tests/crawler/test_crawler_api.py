"""网页爬虫页面的 API 契约。

子进程抓取在单独的 runner 里；这里用 monkeypatch 把 start_job 换成记录器，
只验证权限、参数校验、任务生命周期和文件读取，不打真实网络。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import settings
from app.services.crawler import runner


def _payload(**overrides):
    value = {
        "urls": ["https://example.com/docs"],
        "max_depth": 1,
        "max_pages": 10,
        "delay_seconds": 0,
        "same_origin": True,
        "respect_robots": True,
    }
    value.update(overrides)
    return value


def test_create_list_detail_cancel(client, monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "crawler_data_dir", str(tmp_path / "crawls"))
    started: list[str] = []
    monkeypatch.setattr(runner, "start_job", lambda job_id: started.append(job_id))

    created = client.post("/api/v1/crawler/jobs", json=_payload())
    assert created.status_code == 202, created.text
    job = created.json()
    assert job["status"] == "queued"
    assert job["seed_urls"] == ["https://example.com/docs"]
    assert job["saved_count"] == 0
    assert started == [job["id"]]

    listed = client.get("/api/v1/crawler/jobs")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == job["id"]

    detail = client.get(f"/api/v1/crawler/jobs/{job['id']}")
    assert detail.status_code == 200
    assert detail.json()["log_tail"] == ""
    assert detail.json()["files"] == []

    cancelled = client.post(f"/api/v1/crawler/jobs/{job['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_rejects_private_and_bad_urls(client, monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "crawler_data_dir", str(tmp_path / "crawls"))
    monkeypatch.setattr(settings, "crawler_allow_private", False)

    private = client.post("/api/v1/crawler/jobs", json=_payload(urls=["http://127.0.0.1:8000/"]))
    assert private.status_code == 422

    bad = client.post("/api/v1/crawler/jobs", json=_payload(urls=["ftp://example.com/file"]))
    assert bad.status_code == 422

    empty = client.post("/api/v1/crawler/jobs", json=_payload(urls=["", "   "]))
    assert empty.status_code == 422


def test_files_are_read_from_managed_output(client, monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "crawler_data_dir", str(tmp_path / "crawls"))
    monkeypatch.setattr(runner, "start_job", lambda _job_id: None)

    created = client.post("/api/v1/crawler/jobs", json=_payload())
    assert created.status_code == 202
    job = created.json()
    output = tmp_path / "crawls" / job["output_dir"]
    output.mkdir(parents=True, exist_ok=True)
    (output / "manifest.jsonl").write_text(
        json.dumps({"status": "saved", "title": "Home", "canonical_url": "https://example.com/"}) + "\n",
        encoding="utf-8",
    )
    (output / "run.log").write_text("$ crawl\n完成\n", encoding="utf-8")

    detail = client.get(f"/api/v1/crawler/jobs/{job['id']}")
    assert detail.status_code == 200
    assert detail.json()["saved_count"] == 1
    assert "完成" in detail.json()["log_tail"]
    assert {item["path"] for item in detail.json()["files"]} == {"manifest.jsonl", "run.log"}
    assert detail.json()["pages"] == [
        {
            "url": "https://example.com/",
            "final_url": "",
            "status": "saved",
            "title": "Home",
            "http_status": 0,
            "error": "",
            "depth": 0,
            "html_path": "",
            "text_path": "",
        }
    ]

    downloaded = client.get(f"/api/v1/crawler/jobs/{job['id']}/files/manifest.jsonl")
    assert downloaded.status_code == 200
    assert downloaded.headers["x-content-type-options"] == "nosniff"


def test_file_download_rejects_path_traversal(client, monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "crawler_data_dir", str(tmp_path / "crawls"))
    monkeypatch.setattr(runner, "start_job", lambda _job_id: None)
    created = client.post("/api/v1/crawler/jobs", json=_payload())
    job = created.json()

    response = client.get(f"/api/v1/crawler/jobs/{job['id']}/files/%2e%2e%2fmanifest.jsonl")
    assert response.status_code == 404


def test_crawler_disabled_returns_404(client, monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "crawler_data_dir", str(tmp_path / "crawls"))
    monkeypatch.setattr(settings, "crawler_enabled", False)
    response = client.get("/api/v1/crawler/jobs")
    assert response.status_code == 404
