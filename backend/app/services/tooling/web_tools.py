"""联网工具：``web_search``（可配置搜索服务）+ ``web_fetch``（读公开网页正文）。

## 为什么需要这两个工具

Agent 的默认知识来源是「知识库 + 长期记忆」，但这两者都只覆盖**已经进过平台
的资料**。复刻网站、调研技术选型、核实版本与价格这类任务，答案在公网上，
不在库里。没有联网工具时模型只有两个选择：反复检索同一个空结果，或者
凭空编一个答案——前者烧光轮次，后者更糟。

这里的契约很窄，故意不做「浏览器」那件事：

- ``web_search`` 只返回标题 / 链接 / 摘要，**不抓正文**。要不要读某一页，
  由模型根据摘要决定。
- ``web_fetch`` 只抓一个 URL 并抽正文纯文本，**不执行页面脚本**、不携带
  Cookie、不跟随跳转。要交互（点击、填表、登录态）请用 ``browser.*``。

## 安全边界

* 抓取复用 ``workflows/http_node.fetch_http``：只允许 http/https、拒绝
  userinfo、默认拒绝环回/私网/链路本地/云元数据地址、不跟随 302；
* 出网前过 ``data_egress.check_destination``（与模型调用同一套租户白名单）；
* 搜索密钥只来自环境变量，**不进工具参数、不落库、不进错误信息**；
* 结果按字符上限截断后再回灌模型，避免一页 2 MB 的 HTML 把上下文吃光。

## provider 的取舍

搜索服务没有事实标准，所以这里只做「请求构造 + 响应归一化」的薄适配层，
新增一家就是加一个 ``SearchProvider``。**没配 provider 就不注册工具**：
让模型看见一个永远失败的工具，只会让它把轮次浪费在重试上。
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition, now_utc
from app.services.governance.data_egress import check_destination
from app.workflows.http_node import HttpPolicyError, fetch_http

logger = logging.getLogger(__name__)

WEB_SEARCH_TOOL = "web_search"
WEB_FETCH_TOOL = "web_fetch"
# 搜索服务密钥在 Secret 里的名字：界面上不需要再填一次，服务端按名字取。
SEARCH_KEY_SECRET = "WEB_SEARCH_API_KEY"
WEB_TOOL_NAMES = frozenset({WEB_SEARCH_TOOL, WEB_FETCH_TOOL})

_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "minLength": 1,
            "maxLength": 500,
            "description": "检索词。用自然语言或关键词都可以，越具体越好。",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 10,
            "default": 5,
            "description": "返回几条结果",
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}

_FETCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "url": {
            "type": "string",
            "minLength": 1,
            "maxLength": 2048,
            "description": "http/https 公网地址；搜索结果的 url 或用户给的链接。",
        },
        "max_chars": {
            "type": "integer",
            "minimum": 500,
            "maximum": 50_000,
            "default": 8_000,
            "description": "回灌给模型的正文上限（字符）",
        },
    },
    "required": ["url"],
    "additionalProperties": False,
}

SEARCH_DESCRIPTION = (
    "在公网上检索信息。**知识库和记忆里查不到时用它**：输入检索词，"
    "返回标题、链接与摘要。需要正文时再用 web_fetch 打开具体链接。"
)

FETCH_DESCRIPTION = (
    "打开一个公网 URL 并抽取正文纯文本，用于读官方文档、搜索结果页面或待复刻的原站。"
    "不执行页面脚本、不跟随跳转；需要点击/填表时改用 browser.*。"
    "结果带 fetched_at（服务端抓取时间）与 content_sha256（正文指纹），做调研时把这两项填进证据表。"
)


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str
    snippet: str

    def to_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet}


@dataclass(frozen=True)
class SearchProvider:
    """一家搜索服务的适配器：怎么发请求、怎么把响应拆成统一的结果。"""

    name: str
    endpoint: str
    parse: Callable[[dict[str, Any]], list[SearchHit]]


def _tavily_parse(data: dict[str, Any]) -> list[SearchHit]:
    hits: list[SearchHit] = []
    for item in data.get("results") or ():
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        hits.append(
            SearchHit(
                title=str(item.get("title") or url),
                url=url,
                snippet=str(item.get("content") or ""),
            )
        )
    return hits


def _serper_parse(data: dict[str, Any]) -> list[SearchHit]:
    hits: list[SearchHit] = []
    for item in data.get("organic") or ():
        if not isinstance(item, dict):
            continue
        url = str(item.get("link") or "").strip()
        if not url:
            continue
        hits.append(
            SearchHit(
                title=str(item.get("title") or url),
                url=url,
                snippet=str(item.get("snippet") or ""),
            )
        )
    return hits


def _bocha_parse(data: dict[str, Any]) -> list[SearchHit]:
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    pages = payload.get("webPages") if isinstance(payload, dict) else None
    values = (pages or {}).get("value") if isinstance(pages, dict) else None
    hits: list[SearchHit] = []
    for item in values or ():
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        hits.append(
            SearchHit(
                title=str(item.get("name") or url),
                url=url,
                snippet=str(item.get("snippet") or item.get("summary") or ""),
            )
        )
    return hits


PROVIDERS: dict[str, SearchProvider] = {
    "tavily": SearchProvider("tavily", "https://api.tavily.com/search", _tavily_parse),
    "serper": SearchProvider("serper", "https://google.serper.dev/search", _serper_parse),
    "bocha": SearchProvider("bocha", "https://api.bochaai.com/v1/web-search", _bocha_parse),
}


def _setting(key: str, fallback: str) -> str:
    """租户级运行配置优先，没有覆盖时回落到 `Settings`。

    `runtime_settings` 关着时 `runtime_config` 逐字节等价于读 `Settings`，
    所以这里不需要再判开关。
    """
    try:
        value = runtime_config.get_setting(key)
    except (KeyError, AppError):
        return fallback
    return str(value) if value not in (None, "") else fallback


def _provider(name: str | None = None) -> SearchProvider | None:
    resolved = (name if name is not None else settings.web_search_provider).strip().lower()
    if not resolved:
        return None
    return PROVIDERS.get(resolved)


def search_key(db: Session | None) -> str:
    """搜索服务的密钥：先读本租户的 Secret，再回落到环境变量。

    凭据不进 `runtime_settings` 白名单（那是行为参数的地方），所以界面上配 key
    走的是 Secret 页，服务端在调用时按名字取。没有 `db` 时只能读环境变量——
    这与既有调用方（健康检查、单元测试）的历史行为一致。
    """
    if db is not None:
        try:
            from app.services.governance import secrets

            record = secrets.get_by_name(db, SEARCH_KEY_SECRET)
            if record is not None:
                return secrets.decrypt_value(record.name, record.ciphertext).strip()
        except Exception:  # 没配 SECRETS_KEY / 解密失败：退回环境变量，不阻断工具
            logger.info("search secret unavailable, falling back to env", exc_info=True)
    return settings.web_search_api_key.strip()


def web_search_available(db: Session | None = None) -> bool:
    """搜索工具是否具备注册条件（provider 已知 + 有密钥与地址）。"""
    provider = _provider(_setting("web_search_provider", settings.web_search_provider))
    if provider is None:
        return False
    if not search_key(db):
        return False
    endpoint = _setting("web_search_endpoint", settings.web_search_endpoint).strip()
    return bool(endpoint or provider.endpoint)


def _search_request(
    query: str, limit: int, *, db: Session | None = None
) -> tuple[str, dict[str, str], dict[str, Any]]:
    provider = _provider(_setting("web_search_provider", settings.web_search_provider))
    if provider is None:
        raise AppError(
            ErrorCode.TOOL_DISABLED,
            "未配置搜索服务（WEB_SEARCH_PROVIDER），web_search 不可用",
            status_code=403,
        )
    endpoint = (_setting("web_search_endpoint", settings.web_search_endpoint) or provider.endpoint).strip()
    key = search_key(db)
    if provider.name == "tavily":
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        body: dict[str, Any] = {
            "query": query,
            "max_results": limit,
            "search_depth": "basic",
            "include_answer": False,
        }
    elif provider.name == "serper":
        headers = {"X-API-KEY": key, "Content-Type": "application/json"}
        body = {"q": query, "num": limit}
    else:  # bocha
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        body = {"query": query, "count": limit, "summary": False}
    return endpoint, headers, body


def _origin_of(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


class _TextExtractor(HTMLParser):
    """把 HTML 拆成「可读的纯文本」。

    不追求还原结构，只要**顺序正确、不把 script/style 混进来**：
    模型读的是内容，不是 DOM。块级标签补换行，避免整页挤成一行。
    """

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "head"}
    _BLOCK_TAGS = {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "td",
        "th",
        "section",
        "article",
        "header",
        "footer",
        "main",
        "nav",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
        "blockquote",
        "table",
        "ul",
        "ol",
        "form",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title: list[str] = []
        self._parts: list[str] = []

    @property
    def title(self) -> str:
        return "".join(self._title).strip()

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [line.strip() for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag == "title":
            self._in_title = True
        if tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "title":
            self._in_title = False
        if tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title.append(data)
            return
        if self._skip_depth:
            return
        if data.strip():
            self._parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    """返回 (标题, 正文)。解析失败时退化成「按标签粗暴剥掉」而不是报错。"""
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        logger.debug("HTML 解析失败，退化为纯文本截取", exc_info=True)
        return "", _strip_tags_fallback(html)
    return parser.title, parser.text()


def _strip_tags_fallback(html: str) -> str:
    out: list[str] = []
    depth = 0
    for char in html:
        if char == "<":
            depth += 1
        elif char == ">":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(char)
    return " ".join("".join(out).split())


def _json_or_none(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


async def _search(
    query: str, limit: int, *, transport: Any = None, db: Session | None = None
) -> dict[str, Any]:
    endpoint, headers, body = _search_request(query, limit, db=db)
    check_destination("web", _origin_of(endpoint))
    try:
        response = await fetch_http(
            url=endpoint,
            method="POST",
            headers=headers,
            body=body,
            timeout_seconds=settings.web_search_timeout_seconds,
            max_response_bytes=settings.web_fetch_max_bytes,
            transport=transport,
            # 注入 transport 表示「这次不出网」（测试），DNS 也就没必要解析。
            check_dns=transport is None,
        )
    except HttpPolicyError as exc:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, exc.message, status_code=502) from exc

    if not response["ok"]:
        # 上游的错误正文可能带 key 片段，**只回状态码**。
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"搜索服务返回 HTTP {response['status']}",
            status_code=502,
        )
    data = _json_or_none(response["text"])
    if data is None:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "搜索服务返回的不是 JSON", status_code=502)

    provider = _provider()
    hits = provider.parse(data) if provider is not None else []
    results = [
        SearchHit(
            title=_truncate(hit.title, 200),
            url=hit.url,
            snippet=_truncate(hit.snippet, 400),
        ).to_dict()
        for hit in hits[:limit]
    ]
    return {
        "count": len(results),
        "results": results,
        "provider": provider.name if provider is not None else "",
        "hint": (
            "结果为空不等于「没有答案」：换一组更短的关键词再试一次；"
            "仍为空就直接用 web_fetch 打开已知官网，或向用户说明缺口。"
        )
        if not results
        else "引用时给出 url；摘要不够就 web_fetch 打开具体页面。",
    }


async def _fetch(url: str, max_chars: int, *, transport: Any = None) -> dict[str, Any]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "url 必须是 http/https 公网地址",
            status_code=422,
        )
    check_destination("web", _origin_of(url))
    limit = max_chars or settings.web_fetch_max_chars
    limit = min(limit, 50_000)

    try:
        response = await fetch_http(
            url=url,
            method="GET",
            headers={"User-Agent": "Prism/1.0 (+web_fetch)"},
            timeout_seconds=settings.web_search_timeout_seconds,
            max_response_bytes=settings.web_fetch_max_bytes,
            transport=transport,
            check_dns=transport is None,
            allowed_hosts=settings.web_allowed_hosts,
        )
    except HttpPolicyError as exc:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, exc.message, status_code=502) from exc

    content_type = str(response["headers"].get("content-type") or "").lower()
    body = response["text"]
    if "html" in content_type or body.lstrip().lower().startswith(("<!doctype", "<html")):
        title, text = html_to_text(body)
    else:
        title, text = "", body
    text = _truncate(text, limit)
    final_url = response["url"] or url
    # 证据字段（调研任务的证据表要用）：
    # - fetched_at 由**服务端**给，模型传不进来，也编不出来；
    # - content_sha256 对**返回给模型的这段正文**取指纹，用于事后核对"当时看到的就是这段"。
    #   刻意不用原始 HTML：广告位/时间戳一变哈希就变，反而没法核对。
    fetched_at = now_utc()
    return {
        "requested_url": url,
        "url": final_url,
        "final_url": final_url,
        "status": response["status"],
        "ok": response["ok"],
        "title": title,
        "chars": len(text),
        "truncated": response["truncated"] or len(text) >= limit,
        "fetched_at": fetched_at.isoformat(),
        "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "text": text,
        "hint": (
            "这是页面正文。引用时给出 url 与 fetched_at；原文摘录必须能在 text 里搜到。"
            "需要交互（点击/填表）请改用 browser.*。"
        ),
    }


async def run_web_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    db: Session | None = None,
) -> dict[str, Any]:
    """执行联网工具。

    ``transport`` 只给测试注入 MockTransport 用；``db`` 用来解析租户级的搜索配置
    （provider / endpoint 走 runtime settings，密钥走 Secret）。
    """
    if tool_name == WEB_SEARCH_TOOL:
        return await _search(
            str(arguments.get("query") or "").strip(),
            int(arguments.get("limit") or 5),
            transport=transport,
            db=db,
        )
    if tool_name == WEB_FETCH_TOOL:
        return await _fetch(
            str(arguments.get("url") or "").strip(),
            int(arguments.get("max_chars") or 8_000),
            transport=transport,
        )
    raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, f"未知联网工具：{tool_name}", status_code=500)


def ensure_web_tools(db: Session) -> list[str]:
    """按配置注册联网工具；已经存在的行一律不动（管理员停用后不被重建）。

    返回本次新注册的工具名。``web_search`` 只有在搜索服务配置齐全时才注册：
    注册一个必然失败的工具，等于把轮次浪费留给模型。
    """
    candidates: list[tuple[str, str, dict[str, Any], float]] = []
    if settings.web_fetch_enabled:
        candidates.append((WEB_FETCH_TOOL, FETCH_DESCRIPTION, _FETCH_SCHEMA, 30.0))
    if web_search_available(db):
        candidates.append((WEB_SEARCH_TOOL, SEARCH_DESCRIPTION, _SEARCH_SCHEMA, 30.0))

    registered: list[str] = []
    for name, description, schema, timeout in candidates:
        if db.scalar(select(ToolDefinition).where(ToolDefinition.name == name)) is not None:
            continue
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=schema,
                execution_type="builtin",
                enabled=True,
                read_only=True,
                timeout_seconds=timeout,
            )
        )
        registered.append(name)
    if registered:
        db.flush()
        logger.info(
            "已注册联网工具",
            extra={"fields": {"tools": sorted(registered)}},
        )
    return registered
