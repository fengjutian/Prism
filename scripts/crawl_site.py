#!/usr/bin/env python3
"""独立网页爬虫：把一个站点抓成「本地目录 + 可读清单」。

只依赖 Python 标准库，不启动 Prism、不连数据库、不需要安装项目依赖：

    python scripts/crawl_site.py https://example.com/docs --out crawl-data

输出结构：

    crawl-data/
      manifest.jsonl              # 每页一行 JSON：URL、状态、指纹、本地文件
      pages/<host>/<slug>-<id>.html
      pages/<host>/<slug>-<id>.txt

设计边界：

* 只抓 `http/https` 静态页面，不执行 JS、不带 Cookie、不登录；
* 默认同站、遵守 robots.txt、每页间隔 1 秒、单页 2 MB、最多 50 页；
* 默认拒绝环回/私网地址；本机调试可显式加 `--allow-private`；
* 重跑默认跳过已保存页面；`--refresh` 重抓，`--retry-failed` 只重试失败页。

它是「下载器」不是「浏览器」：抓不到 SPA 内容时会在 manifest 里写明原因，
而不是用假数据凑数。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import ipaddress
import json
import re
import socket
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

DEFAULT_USER_AGENT = "PrismStandaloneCrawler/1.0"
DEFAULT_OUT = Path("crawl-data")

# 只去掉明确无内容语义的跟踪参数。`ref` 被很多文档站当来源标记，也一并清掉。
_TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "ref",
    "spm",
    "yclid",
    "_ga",
}

_SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}
_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
}
_TEXT_TYPES = ("text/html", "application/xhtml+xml")
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


class CrawlError(Exception):
    """抓取过程中可解释的失败，writer 写进 manifest。"""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class FetchResult:
    requested_url: str
    final_url: str
    status: int
    content_type: str
    body: bytes
    fetched_at: str
    truncated: bool = False


@dataclass
class CrawlConfig:
    out_dir: Path
    max_depth: int = 2
    max_pages: int = 50
    same_origin: bool = True
    delay: float = 1.0
    include: tuple[re.Pattern[str], ...] = ()
    exclude: tuple[re.Pattern[str], ...] = ()
    respect_robots: bool = True
    user_agent: str = DEFAULT_USER_AGENT
    refresh: bool = False
    retry_failed: bool = False
    save_html: bool = True
    save_text: bool = True
    quiet: bool = False

    @property
    def manifest_path(self) -> Path:
        return self.out_dir / "manifest.jsonl"


@dataclass
class CrawlSummary:
    attempted: int = 0
    saved: int = 0
    skipped: int = 0
    failed: int = 0
    resumed: int = 0
    bytes: int = 0


@dataclass
class _RobotsEntry:
    parser: RobotFileParser | None = None
    blocked: bool = False


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def canonicalize_url(url: str) -> str:
    """规范化 URL，作为去重键。

    只做**保守**处理：scheme/host 小写、去默认端口、去 fragment、去跟踪参数、
    排序 query。路径不合并 `//`、不去尾斜杠——改了路径可能请求到另一个资源。
    """
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise CrawlError("只支持 http/https URL")
    if not parsed.hostname:
        raise CrawlError("URL 缺少主机")
    if parsed.username or parsed.password:
        raise CrawlError("URL 不允许包含用户名/密码")

    host = parsed.hostname.lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError as exc:
        raise CrawlError("URL 端口非法") from exc
    if port == _default_port(scheme):
        port = None
    if ":" in host:
        netloc = f"[{host}]"
    else:
        netloc = host
    if port is not None:
        netloc = f"{netloc}:{port}"

    pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not _is_tracking_param(key)
    ]
    pairs.sort(key=lambda item: item[0])
    query = urlencode(pairs, doseq=True)
    path = parsed.path or "/"
    return urlunparse((scheme, netloc, path, "", query, ""))


def _is_tracking_param(name: str) -> bool:
    lowered = name.lower()
    return lowered.startswith("utm_") or lowered in _TRACKING_PARAMS


def site_key(url: str) -> tuple[str, int | None]:
    """同站判断键：host + 显式端口。http 与 https 的默认端口不算不同站。"""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        port = None
    return host, port


def origin_of(url: str) -> str:
    """返回 `scheme://host[:port]`；默认端口省略，便于拼 `robots.txt`。"""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = host if port in (None, _default_port(scheme)) else f"{host}:{port}"
    return f"{scheme}://{netloc}"


def _is_private_ip(value: str) -> bool:
    raw = value.split("%", 1)[0]
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return True
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return not address.is_global


def validate_public_url(url: str, *, allow_private: bool = False) -> None:
    """拒绝环回/私网/链路本地/保留地址。DNS 解析失败也拒绝，不猜测。"""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise CrawlError("只支持 http/https URL")
    if not parsed.hostname:
        raise CrawlError("URL 缺少主机")
    if parsed.username or parsed.password:
        raise CrawlError("URL 不允许包含用户名/密码")
    if allow_private:
        return

    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise CrawlError(f"拒绝本地主机：{host}")
    try:
        port = parsed.port or _default_port(scheme)
    except ValueError as exc:
        raise CrawlError("URL 端口非法") from exc
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise CrawlError(f"无法解析主机：{host}") from exc
    for info in infos:
        address = info[4][0]
        if _is_private_ip(address):
            raise CrawlError(f"拒绝私网/环回地址：{host} -> {address}")


class _PageParser(HTMLParser):
    """抽出标题、正文和 `<a href>`。不执行脚本，不保留样式。"""

    def __init__(self, page_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.page_url = page_url
        self.base_href = ""
        self._title_parts: list[str] = []
        self._text_parts: list[str] = []
        self._links: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        values = {key.lower(): value for key, value in attrs}
        if lowered in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if lowered == "base" and values.get("href"):
            self.base_href = values["href"] or ""
        elif lowered == "title":
            self._in_title = True
        elif lowered in _BLOCK_TAGS:
            self._text_parts.append("\n")
        if lowered == "a":
            href = values.get("href")
            if href:
                self._links.append(href)
        if lowered == "img":
            alt = values.get("alt")
            if alt:
                self._text_parts.append(f" {alt} ")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if lowered == "title":
            self._in_title = False
        elif lowered in _BLOCK_TAGS:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self._title_parts.append(data)
        else:
            self._text_parts.append(data)

    def title(self) -> str:
        return _normalize_inline(" ".join(self._title_parts))

    def text(self) -> str:
        raw = "".join(self._text_parts).replace("\xa0", " ")
        lines = [_normalize_inline(line) for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)

    def links(self) -> list[str]:
        return self._links


def _normalize_inline(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _strip_tags_fallback(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value)
    lines = [_normalize_inline(line) for line in unescape(text).splitlines()]
    return "\n".join(line for line in lines if line)


def extract_page(html_text: str, page_url: str) -> tuple[str, str, list[str]]:
    """返回 `(title, text, absolute_links)`。解析失败时退化为去标签文本。"""
    parser = _PageParser(page_url)
    try:
        parser.feed(html_text)
        parser.close()
    except Exception as exc:  # noqa: BLE001 - 第三方 HTML 不可信，失败要降级
        print(f"警告：HTML 解析失败，改为去标签文本（{exc}）", file=sys.stderr)
        return "", _strip_tags_fallback(html_text), []

    base = urljoin(page_url, parser.base_href) if parser.base_href else page_url
    links: list[str] = []
    seen: set[str] = set()
    for raw in parser.links():
        if raw.startswith("#"):
            continue
        absolute = urljoin(base, raw).split("#", 1)[0]
        if absolute.startswith(("http://", "https://")) and absolute not in seen:
            seen.add(absolute)
            links.append(absolute)
    return parser.title(), parser.text(), links


def detect_charset(body: bytes, content_type: str) -> str:
    match = re.search(r"charset\s*=\s*[\"']?([\w.:-]+)", content_type or "", re.I)
    if match:
        return match.group(1)
    head = body[:4096].decode("ascii", errors="ignore")
    match = re.search(r"<meta[^>]+charset\s*=\s*[\"']?([\w.:-]+)", head, re.I)
    if match:
        return match.group(1)
    match = re.search(r"content\s*=\s*[\"'][^\"']*charset\s*=\s*([\w.:-]+)", head, re.I)
    return match.group(1) if match else ""


def decode_body(body: bytes, content_type: str) -> str:
    declared = detect_charset(body, content_type)
    candidates = [declared, "utf-8", "gb18030"]
    seen: set[str] = set()
    for encoding in candidates:
        if not encoding:
            continue
        key = encoding.lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            return body.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


def _safe_component(value: str, fallback: str, *, limit: int = 60) -> str:
    cleaned = re.sub(r"[^\w.-]+", "_", value, flags=re.UNICODE).strip("._-")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        cleaned = fallback
    if cleaned.upper() in _WINDOWS_RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned[:limit].rstrip("._-") or fallback


def page_paths(out_dir: Path, canonical_url: str) -> tuple[Path, Path]:
    """返回 `(html_path, text_path)`；路径可读、无目录穿越、带 URL 短指纹。"""
    parsed = urlparse(canonical_url)
    host = _safe_component((parsed.hostname or "site").lower(), "site", limit=80)
    if parsed.port:
        host = f"{host}_{parsed.port}"
    path = unquote(parsed.path).strip("/") or "index"
    if path.lower().endswith((".html", ".htm", ".xhtml")):
        path = path.rsplit(".", 1)[0]
    slug = _safe_component(path.replace("/", "_"), "index")
    digest = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:8]
    stem = f"{slug}-{digest}"
    folder = out_dir / "pages" / host
    return folder / f"{stem}.html", folder / f"{stem}.txt"


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def save_page(
    out_dir: Path,
    canonical_url: str,
    *,
    raw: bytes,
    text: str,
    save_html: bool,
    save_text: bool,
) -> tuple[str, str]:
    html_path, text_path = page_paths(out_dir, canonical_url)
    saved_html = ""
    saved_text = ""
    if save_html:
        _write_atomic(html_path, raw)
        saved_html = html_path.relative_to(out_dir).as_posix()
    if save_text:
        _write_atomic(text_path, text.encode("utf-8"))
        saved_text = text_path.relative_to(out_dir).as_posix()
    return saved_html, saved_text


class Manifest:
    """`manifest.jsonl` 的追加写入器；同一 URL 后写覆盖先读。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.records: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("canonical_url"):
                self.records[str(record["canonical_url"])] = record

    def get(self, canonical_url: str) -> dict[str, Any] | None:
        return self.records.get(canonical_url)

    def append(self, record: dict[str, Any]) -> None:
        canonical_url = str(record["canonical_url"])
        self.records[canonical_url] = record
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


class SafeRedirectHandler(HTTPRedirectHandler):
    """urllib 的默认跳转不检查目标，会把公网 URL 带到 127.0.0.1。"""

    max_repeats = 2

    def __init__(self, *, allow_private: bool, max_redirects: int) -> None:
        super().__init__()
        self.allow_private = allow_private
        self.max_redirections = max_redirects

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        target = urljoin(req.full_url, newurl)
        validate_public_url(target, allow_private=self.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, target)


class Fetcher:
    def __init__(
        self,
        *,
        timeout: float = 20.0,
        max_bytes: int = 2 * 1024 * 1024,
        user_agent: str = DEFAULT_USER_AGENT,
        allow_private: bool = False,
        max_redirects: int = 5,
    ) -> None:
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        self.allow_private = allow_private
        self._opener = build_opener(
            SafeRedirectHandler(
                allow_private=allow_private, max_redirects=max_redirects
            )
        )

    def fetch(self, url: str, *, accept_error: bool = False) -> FetchResult:
        validate_public_url(url, allow_private=self.allow_private)
        request = Request(
            url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            response = self._opener.open(request, timeout=self.timeout)
        except HTTPError as exc:
            if not accept_error:
                raise CrawlError(f"HTTP {exc.code}", status=exc.code) from exc
            response = exc
        except URLError as exc:
            raise CrawlError(f"网络错误：{exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise CrawlError(f"网络错误：{exc}") from exc

        with response:
            status = int(
                getattr(response, "status", None) or getattr(response, "code", 0) or 0
            )
            final_url = response.geturl()
            content_type = response.headers.get("Content-Type", "") or ""
            content_encoding = (
                response.headers.get("Content-Encoding", "") or ""
            ).lower()
            try:
                raw = response.read(self.max_bytes + 1)
            except (OSError, ValueError) as exc:
                raise CrawlError(f"读取响应失败：{exc}") from exc

        truncated = len(raw) > self.max_bytes
        if truncated:
            raw = raw[: self.max_bytes]
        if content_encoding == "gzip" or raw[:2] == b"\x1f\x8b":
            try:
                raw = gzip.decompress(raw)
            except (OSError, EOFError):
                pass
        if len(raw) > self.max_bytes:
            raw = raw[: self.max_bytes]
            truncated = True
        return FetchResult(
            requested_url=url,
            final_url=final_url,
            status=status,
            content_type=content_type,
            body=raw,
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            truncated=truncated,
        )


class RobotsCache:
    def __init__(
        self, fetcher: Fetcher, user_agent: str, *, enabled: bool = True
    ) -> None:
        self.fetcher = fetcher
        self.user_agent = user_agent
        self.enabled = enabled
        self._cache: dict[str, _RobotsEntry] = {}

    def _entry(self, url: str) -> _RobotsEntry:
        origin = origin_of(url)
        cached = self._cache.get(origin)
        if cached is not None:
            return cached
        entry = _RobotsEntry()
        try:
            result = self.fetcher.fetch(f"{origin}/robots.txt", accept_error=True)
        except CrawlError as exc:
            print(
                f"警告：{origin}/robots.txt 读取失败，按放行处理（{exc.message}）",
                file=sys.stderr,
            )
            self._cache[origin] = entry
            return entry
        if result.status in (401, 403):
            entry.blocked = True
        elif 200 <= result.status < 300:
            parser = RobotFileParser()
            parser.set_url(f"{origin}/robots.txt")
            parser.parse(result.body.decode("utf-8", errors="replace").splitlines())
            entry.parser = parser
        elif result.status in (404, 410):
            entry.parser = None
        else:
            print(
                f"警告：{origin}/robots.txt 返回 {result.status}，按放行处理",
                file=sys.stderr,
            )
        self._cache[origin] = entry
        return entry

    def can_fetch(self, url: str) -> bool:
        if not self.enabled:
            return True
        entry = self._entry(url)
        if entry.blocked:
            return False
        if entry.parser is None:
            return True
        return entry.parser.can_fetch(self.user_agent, url)

    def delay_for(self, url: str) -> float:
        if not self.enabled:
            return 0.0
        entry = self._entry(url)
        if entry.parser is None:
            return 0.0
        delay = entry.parser.crawl_delay(self.user_agent)
        return min(float(delay or 0.0), 5.0)


def _record_base(
    *,
    requested_url: str,
    final_url: str,
    depth: int,
    status: str,
    title: str = "",
    http_status: int = 0,
    content_type: str = "",
    content_sha256: str = "",
    html_path: str = "",
    text_path: str = "",
    fetched_at: str = "",
    error: str = "",
    links: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "canonical_url": requested_url,
        "url": requested_url,
        "final_url": final_url,
        "depth": depth,
        "status": status,
        "http_status": http_status,
        "content_type": content_type,
        "title": title,
        "content_sha256": content_sha256,
        "html_path": html_path,
        "text_path": text_path,
        "fetched_at": fetched_at,
        "error": error,
        # 续跑时不用重抓已保存页面也能拿到下一层链接。
        "links": links or [],
    }


def _saved_files_exist(record: dict[str, Any], out_dir: Path) -> bool:
    """已经 saved 的记录，如果本地文件被人删了，应该允许重抓。"""
    if record.get("status") != "saved":
        return True
    paths = [
        str(path) for path in (record.get("html_path"), record.get("text_path")) if path
    ]
    return bool(paths) and all((out_dir / path).is_file() for path in paths)


def _in_scope(
    url: str, allowed_sites: set[tuple[str, int | None]], same_origin: bool
) -> bool:
    return not same_origin or site_key(url) in allowed_sites


def _matches_patterns(
    url: str, include: tuple[re.Pattern[str], ...], exclude: tuple[re.Pattern[str], ...]
) -> bool:
    if any(pattern.search(url) for pattern in exclude):
        return False
    if include and not any(pattern.search(url) for pattern in include):
        return False
    return True


def crawl(
    seeds: list[str],
    config: CrawlConfig,
    fetcher: Fetcher,
    *,
    robots: RobotsCache | None = None,
    manifest: Manifest | None = None,
    log: Any = print,
) -> CrawlSummary:
    """BFS 抓取；返回计数。`fetcher` 可注入，测试不必打真实网络。"""
    canonical_seeds = [canonicalize_url(seed) for seed in seeds]
    allowed_sites = {site_key(seed) for seed in canonical_seeds}
    robots = robots or RobotsCache(
        fetcher,
        config.user_agent,
        enabled=config.respect_robots,
    )
    manifest = manifest or Manifest(config.manifest_path)
    summary = CrawlSummary()
    visited: set[str] = set()
    queued: set[str] = set(canonical_seeds)
    queue: deque[tuple[str, int]] = deque((seed, 0) for seed in canonical_seeds)

    def say(message: str) -> None:
        if not config.quiet:
            log(message)

    def enqueue(candidate: str, next_depth: int) -> None:
        if candidate in visited or candidate in queued:
            return
        if not _in_scope(candidate, allowed_sites, config.same_origin):
            return
        if not _matches_patterns(candidate, config.include, config.exclude):
            return
        queued.add(candidate)
        queue.append((candidate, next_depth))

    while queue and summary.attempted < config.max_pages:
        url, depth = queue.popleft()
        if url in visited:
            continue
        visited.add(url)

        previous = manifest.get(url)
        if previous and not config.refresh:
            retry = config.retry_failed and previous.get("status") == "failed"
            if not retry and _saved_files_exist(previous, config.out_dir):
                summary.resumed += 1
                # 续跑时不重抓已保存页，但要接着走它记录下来的下一层链接。
                if depth < config.max_depth:
                    for raw_link in previous.get("links") or []:
                        try:
                            candidate = canonicalize_url(str(raw_link))
                        except CrawlError:
                            continue
                        enqueue(candidate, depth + 1)
                continue

        if config.respect_robots and not robots.can_fetch(url):
            summary.skipped += 1
            manifest.append(
                _record_base(
                    requested_url=url,
                    final_url=url,
                    depth=depth,
                    status="skipped",
                    error="robots_disallowed",
                )
            )
            say(f"skip  robots  {url}")
            continue

        if summary.attempted >= config.max_pages:
            break
        summary.attempted += 1
        say(f"[{summary.attempted}/{config.max_pages}] {url}")
        wait = max(config.delay, robots.delay_for(url))
        if wait > 0:
            time.sleep(min(wait, 5.0))
        try:
            page = fetcher.fetch(url)
        except CrawlError as exc:
            summary.failed += 1
            manifest.append(
                _record_base(
                    requested_url=url,
                    final_url=url,
                    depth=depth,
                    status="failed",
                    http_status=exc.status or 0,
                    error=exc.message,
                )
            )
            say(f"fail  {exc.message}  {url}")
            continue

        summary.bytes += len(page.body)
        try:
            visited.add(canonicalize_url(page.final_url))
        except CrawlError:
            pass
        content_type = page.content_type.lower()
        is_html = any(item in content_type for item in _TEXT_TYPES)
        is_plain = content_type.startswith("text/plain")
        if not content_type:
            is_html = (
                page.body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html"))
            )
        if not is_html and not is_plain:
            summary.skipped += 1
            manifest.append(
                _record_base(
                    requested_url=url,
                    final_url=page.final_url,
                    depth=depth,
                    status="skipped",
                    http_status=page.status,
                    content_type=page.content_type,
                    fetched_at=page.fetched_at,
                    error="unsupported_content_type",
                )
            )
            say(f"skip  {page.content_type or 'unknown'}  {url}")
            continue

        text_body = decode_body(page.body, page.content_type)
        if is_html:
            title, text, links = extract_page(text_body, page.final_url)
        else:
            title, text, links = "", text_body.strip(), []
        if not title:
            title = _fallback_title(page.final_url)

        try:
            html_path, text_path = save_page(
                config.out_dir,
                url,
                raw=page.body,
                text=text,
                save_html=config.save_html,
                save_text=config.save_text,
            )
        except OSError as exc:
            summary.failed += 1
            manifest.append(
                _record_base(
                    requested_url=url,
                    final_url=page.final_url,
                    depth=depth,
                    status="failed",
                    http_status=page.status,
                    content_type=page.content_type,
                    fetched_at=page.fetched_at,
                    error=f"写入本地文件失败：{exc}",
                )
            )
            continue

        canonical_links: list[str] = []
        for link in links:
            try:
                candidate = canonicalize_url(link)
            except CrawlError:
                continue
            if candidate not in canonical_links:
                canonical_links.append(candidate)

        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        manifest.append(
            _record_base(
                requested_url=url,
                final_url=page.final_url,
                depth=depth,
                status="saved",
                title=title,
                http_status=page.status,
                content_type=page.content_type,
                content_sha256=digest,
                html_path=html_path,
                text_path=text_path,
                fetched_at=page.fetched_at,
                links=canonical_links,
            )
        )
        summary.saved += 1
        say(f"  saved  {title[:60] or url}")

        if depth >= config.max_depth:
            continue
        for candidate in canonical_links:
            enqueue(candidate, depth + 1)

    return summary


def _fallback_title(url: str) -> str:
    parsed = urlparse(url)
    path = unquote(parsed.path).strip("/")
    if path:
        return path.rsplit("/", 1)[-1] or parsed.hostname or url
    return parsed.hostname or url


def _configure_output() -> None:
    """重定向时统一 UTF-8；控制台只替换不可编码字符，避免中文路径让进程崩掉。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(errors="replace")
        except Exception:  # noqa: BLE001 - 某些嵌入环境没有 reconfigure
            pass


def _compile_patterns(
    values: list[str], parser: argparse.ArgumentParser, label: str
) -> tuple[re.Pattern[str], ...]:
    compiled: list[re.Pattern[str]] = []
    for value in values:
        try:
            compiled.append(re.compile(value))
        except re.error as exc:
            parser.error(f"{label} 不是合法正则：{value}（{exc}）")
    return tuple(compiled)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="独立网页爬虫：抓取站点并保存到本地目录（只依赖标准库）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python scripts/crawl_site.py https://example.com/docs --out crawl-data\n"
            "  python scripts/crawl_site.py https://example.com --max-depth 2 --max-pages 100\n"
            "  python scripts/crawl_site.py http://127.0.0.1:8000 --allow-private --no-robots\n"
            "  python scripts/crawl_site.py https://example.com --refresh --retry-failed\n"
        ),
    )
    parser.add_argument("urls", nargs="+", help="种子 URL，可写多个")
    parser.add_argument(
        "-o",
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="输出目录（默认 crawl-data）",
    )
    parser.add_argument(
        "--max-depth", type=int, default=2, help="跟链接的深度，0 只抓种子（默认 2）"
    )
    parser.add_argument(
        "--max-pages", type=int, default=50, help="最多尝试抓取多少页（默认 50）"
    )
    parser.add_argument(
        "--same-origin",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="只跟同站点（host+端口，允许 http/https）的链接（默认开启）",
    )
    parser.add_argument(
        "--delay", type=float, default=1.0, help="每页之间的最小间隔秒数（默认 1.0）"
    )
    parser.add_argument(
        "--timeout", type=float, default=20.0, help="单页超时秒数（默认 20）"
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=2 * 1024 * 1024,
        help="单页最大字节数（默认 2 MB）",
    )
    parser.add_argument(
        "--max-redirects", type=int, default=5, help="跳转上限（默认 5）"
    )
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="REGEX",
        help="只跟匹配的 URL，可重复",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="REGEX",
        help="跳过匹配的 URL，可重复",
    )
    parser.add_argument(
        "--respect-robots",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="遵守 robots.txt（默认开启）",
    )
    parser.add_argument(
        "--no-robots",
        dest="respect_robots",
        action="store_false",
        help="不读取 robots.txt（等价于 --no-respect-robots）",
    )
    parser.add_argument(
        "--user-agent", default=DEFAULT_USER_AGENT, help="请求 User-Agent"
    )
    parser.add_argument(
        "--format",
        choices=("both", "html", "text"),
        default="both",
        help="保存 raw HTML、正文，或两者都存（默认 both）",
    )
    parser.add_argument("--refresh", action="store_true", help="重抓已保存页面")
    parser.add_argument(
        "--retry-failed", action="store_true", help="只重试 manifest 里失败的页面"
    )
    parser.add_argument(
        "--allow-private", action="store_true", help="允许本机/私网地址（仅调试用）"
    )
    parser.add_argument(
        "--fail-on-error", action="store_true", help="有页面失败时以退出码 1 结束"
    )
    parser.add_argument("--quiet", action="store_true", help="只输出最终汇总")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_depth < 0:
        parser.error("--max-depth 不能小于 0")
    if args.max_pages < 1:
        parser.error("--max-pages 至少为 1")
    if args.delay < 0:
        parser.error("--delay 不能小于 0")
    if args.max_bytes < 1024:
        parser.error("--max-bytes 至少为 1024")
    if args.max_redirects < 1:
        parser.error("--max-redirects 至少为 1")
    if args.timeout <= 0:
        parser.error("--timeout 必须大于 0")

    include = _compile_patterns(args.include, parser, "--include")
    exclude = _compile_patterns(args.exclude, parser, "--exclude")
    try:
        seeds = [canonicalize_url(url) for url in args.urls]
    except CrawlError as exc:
        parser.error(str(exc))

    args.out.mkdir(parents=True, exist_ok=True)
    config = CrawlConfig(
        out_dir=args.out,
        max_depth=args.max_depth,
        max_pages=args.max_pages,
        same_origin=args.same_origin,
        delay=args.delay,
        include=include,
        exclude=exclude,
        respect_robots=args.respect_robots,
        user_agent=args.user_agent,
        refresh=args.refresh,
        retry_failed=args.retry_failed,
        save_html=args.format in ("both", "html"),
        save_text=args.format in ("both", "text"),
        quiet=args.quiet,
    )
    fetcher = Fetcher(
        timeout=args.timeout,
        max_bytes=args.max_bytes,
        user_agent=args.user_agent,
        allow_private=args.allow_private,
        max_redirects=args.max_redirects,
    )
    if args.allow_private:
        print(
            "警告：已关闭私网地址拦截（--allow-private），只应在本机调试使用",
            file=sys.stderr,
        )

    try:
        summary = crawl(
            seeds, config, fetcher, log=lambda message: print(message, file=sys.stderr)
        )
    except KeyboardInterrupt:
        print(
            "\n已中断；已写入的页面和 manifest 保留，可用 --retry-failed 续跑",
            file=sys.stderr,
        )
        return 130

    print(
        f"完成：尝试 {summary.attempted} 页，保存 {summary.saved}，"
        f"跳过 {summary.skipped}，失败 {summary.failed}，复用 {summary.resumed}，"
        f"下载 {summary.bytes / 1024:.1f} KiB",
        file=sys.stderr,
    )
    print(f"输出目录：{args.out.resolve()}", file=sys.stderr)
    if args.fail_on_error and summary.failed:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
