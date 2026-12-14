"""`scripts/crawl_site.py` 的纯本地测试。

脚本在 `scripts/` 下（仓库级工具），不在 `backend/app` 里，所以按路径加载。
所有抓取都走 FakeFetcher 或本机临时 HTTP 服务，不打真实网络。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "crawl_site.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("crawl_site", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


crawl_site = _load_module()


class FakeFetcher:
    # The standalone script is loaded by filename, outside the backend package.
    def __init__(self, pages: dict[str, Any]) -> None:
        self.pages = pages
        self.calls: list[str] = []

    def fetch(self, url: str, *, accept_error: bool = False) -> Any:
        self.calls.append(url)
        result = self.pages.get(url)
        if result is None:
            raise crawl_site.CrawlError("HTTP 404", status=404)
        if isinstance(result, Exception):
            raise result
        return result


def _page(url: str, body: str, *, status: int = 200, content_type: str = "text/html; charset=utf-8"):
    return crawl_site.FetchResult(
        requested_url=url,
        final_url=url,
        status=status,
        content_type=content_type,
        body=body.encode("utf-8"),
        fetched_at="2026-12-07T00:00:00+00:00",
    )


def _config(out_dir: Path, **kwargs) -> Any:
    values = {
        "out_dir": out_dir,
        "max_depth": 2,
        "max_pages": 10,
        "delay": 0,
        "respect_robots": False,
        "quiet": True,
    }
    values.update(kwargs)
    return crawl_site.CrawlConfig(**values)


# ---------------------------------------------------------------------------
# URL 规范化
# ---------------------------------------------------------------------------


def test_canonicalize_removes_tracking_and_defaults():
    assert (
        crawl_site.canonicalize_url("HTTPS://Example.COM:443/a?utm_source=x&b=2&a=1#frag")
        == "https://example.com/a?a=1&b=2"
    )
    assert crawl_site.canonicalize_url("http://example.com:80") == "http://example.com/"


def test_canonicalize_keeps_path_and_rejects_bad_schemes():
    assert crawl_site.canonicalize_url("https://example.com/a//b/") == "https://example.com/a//b/"
    with pytest.raises(crawl_site.CrawlError):
        crawl_site.canonicalize_url("ftp://example.com/file")
    with pytest.raises(crawl_site.CrawlError):
        crawl_site.canonicalize_url("https://user:pass@example.com/")


# ---------------------------------------------------------------------------
# HTML 正文与链接
# ---------------------------------------------------------------------------


def test_extract_page_drops_scripts_and_resolves_links():
    html = """
    <html><head><title> 标题 &amp; 子标题 </title>
    <script>alert('bad')</script></head>
    <body><h1>Hello</h1><p>第一段&nbsp;正文</p>
    <a href="/a">A</a><a href="a#frag">A again</a>
    <a href="#top">top</a><a href="mailto:x@example.com">mail</a></body></html>
    """
    title, text, links = crawl_site.extract_page(html, "https://example.com/docs/index.html")
    assert title == "标题 & 子标题"
    assert "Hello" in text and "第一段 正文" in text
    assert "alert" not in text
    assert links == ["https://example.com/a", "https://example.com/docs/a"]


def test_page_paths_stay_inside_output(tmp_path: Path):
    html_path, text_path = crawl_site.page_paths(tmp_path, "https://example.com/../../etc/passwd")
    assert tmp_path in html_path.parents and tmp_path in text_path.parents
    assert ".." not in html_path.relative_to(tmp_path).as_posix().split("/")


# ---------------------------------------------------------------------------
# 编码与安全
# ---------------------------------------------------------------------------


def test_decode_body_uses_header_and_meta_charset():
    gbk = "中文页面".encode("gbk")
    assert crawl_site.decode_body(gbk, "text/html; charset=gbk") == "中文页面"
    meta = '<meta charset="gbk"><p>中文</p>'.encode("gbk")
    assert "中文" in crawl_site.decode_body(meta, "text/html")


def test_private_urls_are_rejected_unless_explicitly_allowed():
    with pytest.raises(crawl_site.CrawlError):
        crawl_site.validate_public_url("http://127.0.0.1/")
    with pytest.raises(crawl_site.CrawlError):
        crawl_site.validate_public_url("http://localhost/")
    crawl_site.validate_public_url("http://127.0.0.1/", allow_private=True)


# ---------------------------------------------------------------------------
# 抓取循环
# ---------------------------------------------------------------------------


def test_crawl_saves_pages_manifest_and_resumes(tmp_path: Path):
    pages = {
        "https://example.com/": _page(
            "https://example.com/",
            "<html><head><title>Home</title></head><body>"
            '<a href="/a">A</a><a href="/b">B</a>'
            '<a href="https://other.example/x">External</a></body></html>',
        ),
        "https://example.com/a": _page(
            "https://example.com/a",
            "<html><head><title>A</title></head><body>Alpha</body></html>",
        ),
        "https://example.com/b": _page(
            "https://example.com/b",
            "<html><head><title>B</title></head><body>Beta</body></html>",
        ),
    }
    fetcher = FakeFetcher(pages)
    config = _config(tmp_path)

    first = crawl_site.crawl(["https://example.com/"], config, fetcher, log=lambda _: None)
    assert (first.attempted, first.saved, first.failed, first.skipped) == (3, 3, 0, 0)
    assert "https://other.example/x" not in fetcher.calls
    assert (tmp_path / "manifest.jsonl").exists()

    records = [
        json.loads(line)
        for line in (tmp_path / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(records) == 3
    assert all(record["status"] == "saved" for record in records)
    for record in records:
        assert (tmp_path / record["html_path"]).is_file()
        assert (tmp_path / record["text_path"]).is_file()
        assert record["content_sha256"]

    second_fetcher = FakeFetcher({})
    second = crawl_site.crawl(
        ["https://example.com/"],
        _config(tmp_path),
        second_fetcher,
        log=lambda _: None,
    )
    assert second_fetcher.calls == []
    assert (second.attempted, second.saved, second.resumed) == (0, 0, 3)

    # 本地文件被删掉时不能误以为还能复用，应该重抓这一页。
    (tmp_path / records[0]["text_path"]).unlink()
    third = crawl_site.crawl(
        ["https://example.com/"],
        _config(tmp_path),
        FakeFetcher(pages),
        log=lambda _: None,
    )
    assert third.attempted == 1
    assert third.saved == 1


def test_crawl_respects_depth_and_page_budget(tmp_path: Path):
    pages = {
        "https://example.com/": _page(
            "https://example.com/",
            '<a href="/a">A</a><a href="/b">B</a>',
        ),
        "https://example.com/a": _page("https://example.com/a", "<p>A</p>"),
        "https://example.com/b": _page("https://example.com/b", "<p>B</p>"),
    }

    depth_zero = crawl_site.crawl(
        ["https://example.com/"],
        _config(tmp_path / "depth0", max_depth=0),
        FakeFetcher(pages),
        log=lambda _: None,
    )
    assert depth_zero.saved == 1

    budget_one = crawl_site.crawl(
        ["https://example.com/"],
        _config(tmp_path / "budget1", max_pages=1),
        FakeFetcher(pages),
        log=lambda _: None,
    )
    assert budget_one.saved == 1
    assert budget_one.attempted == 1


def test_crawl_skips_robots_disallowed_but_continues(tmp_path: Path):
    pages = {
        "https://example.com/robots.txt": crawl_site.FetchResult(
            requested_url="https://example.com/robots.txt",
            final_url="https://example.com/robots.txt",
            status=200,
            content_type="text/plain",
            body=b"User-agent: *\nDisallow: /private\n",
            fetched_at="2026-12-07T00:00:00+00:00",
        ),
        "https://example.com/": _page(
            "https://example.com/",
            '<a href="/private">P</a><a href="/public">OK</a>',
        ),
        "https://example.com/public": _page("https://example.com/public", "<p>ok</p>"),
    }
    fetcher = FakeFetcher(pages)
    config = _config(tmp_path, respect_robots=True)
    summary = crawl_site.crawl(["https://example.com/"], config, fetcher, log=lambda _: None)

    assert summary.saved == 2
    assert summary.skipped == 1
    assert "https://example.com/private" not in fetcher.calls
    records = [
        json.loads(line)
        for line in (tmp_path / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    private = next(record for record in records if record["canonical_url"].endswith("/private"))
    assert private["status"] == "skipped"
    assert private["error"] == "robots_disallowed"
