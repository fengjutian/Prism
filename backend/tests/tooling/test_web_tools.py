"""联网工具：web_search / web_fetch。

全程不出网：搜索与抓取都通过 `httpx.MockTransport` 打桩，
只有 SSRF 那条用例真的解析了一次 `127.0.0.1`（不建立连接）。
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.services.memory_store.tools import MEMORY_SEARCH_TOOL, run_memory_tool
from app.services.tooling.tool_offload import DEFAULT_ALLOWED_TOOLS
from app.services.tooling.web_tools import (
    SEARCH_KEY_SECRET,
    WEB_FETCH_TOOL,
    WEB_SEARCH_TOOL,
    ensure_web_tools,
    html_to_text,
    run_web_tool,
    web_search_available,
)


def _run(coro):
    return asyncio.run(coro)


def _configure_search(monkeypatch, *, provider: str = "tavily", key: str = "k-123") -> None:
    monkeypatch.setattr(settings, "web_search_provider", provider)
    monkeypatch.setattr(settings, "web_search_api_key", key)
    monkeypatch.setattr(settings, "web_search_endpoint", "")


def _json_transport(payload: dict, *, status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


def test_tavily_results_are_normalized_and_incomplete_hits_skipped(monkeypatch):
    _configure_search(monkeypatch)
    transport = _json_transport(
        {
            "results": [
                {"title": "Next.js Docs", "url": "https://nextjs.org/docs", "content": "App Router"},
                {"title": "坏结果没有 url", "content": "应被跳过"},
            ]
        }
    )

    result = _run(run_web_tool(WEB_SEARCH_TOOL, {"query": "next.js", "limit": 5}, transport=transport))

    assert result["provider"] == "tavily"
    assert result["count"] == 1
    assert result["results"][0]["url"] == "https://nextjs.org/docs"
    assert result["results"][0]["title"] == "Next.js Docs"


def test_serper_and_bocha_shapes_are_supported(monkeypatch):
    _configure_search(monkeypatch, provider="serper")
    serper = _run(
        run_web_tool(
            WEB_SEARCH_TOOL,
            {"query": "x"},
            transport=_json_transport({"organic": [{"title": "A", "link": "https://a.example", "snippet": "sa"}]}),
        )
    )
    assert serper["results"][0] == {
        "title": "A",
        "url": "https://a.example",
        "snippet": "sa",
    }

    _configure_search(monkeypatch, provider="bocha")
    bocha = _run(
        run_web_tool(
            WEB_SEARCH_TOOL,
            {"query": "x"},
            transport=_json_transport(
                {"data": {"webPages": {"value": [{"name": "B", "url": "https://b.example", "snippet": "sb"}]}}}
            ),
        )
    )
    assert bocha["results"][0]["url"] == "https://b.example"


def test_search_without_provider_is_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "web_search_provider", "")
    monkeypatch.setattr(settings, "web_search_api_key", "")

    assert web_search_available() is False
    with pytest.raises(AppError) as exc:
        _run(run_web_tool(WEB_SEARCH_TOOL, {"query": "x"}))
    assert exc.value.code == "tool_disabled"


def test_upstream_error_is_reported_without_leaking_key(monkeypatch):
    _configure_search(monkeypatch, key="super-secret-key")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream complained about super-secret-key")

    with pytest.raises(AppError) as exc:
        _run(
            run_web_tool(
                WEB_SEARCH_TOOL,
                {"query": "x"},
                transport=httpx.MockTransport(handler),
            )
        )
    assert "500" in exc.value.message
    assert "super-secret-key" not in exc.value.message


def test_non_json_upstream_response_fails_cleanly(monkeypatch):
    _configure_search(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    with pytest.raises(AppError) as exc:
        _run(run_web_tool(WEB_SEARCH_TOOL, {"query": "x"}, transport=httpx.MockTransport(handler)))
    assert "JSON" in exc.value.message


def test_html_to_text_drops_scripts_and_keeps_structure():
    title, text = html_to_text(
        "<html><head><title>示例站点</title><style>body{color:red}</style></head>"
        "<body><script>alert(1)</script><h1>标题</h1><p>第一段</p><p>第二段</p></body></html>"
    )

    assert title == "示例站点"
    assert "alert(1)" not in text
    assert "color:red" not in text
    assert "标题" in text and "第一段" in text and "第二段" in text
    # 块级标签之间必须有换行，否则整页会挤成一行
    assert "第一段\n第二段" in text


def test_fetch_extracts_text_and_respects_max_chars():
    html = "<html><head><title>T</title></head><body>" + ("段落内容。" * 500) + "</body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=html,
        )

    result = _run(
        run_web_tool(
            WEB_FETCH_TOOL,
            {"url": "https://example.com/page", "max_chars": 500},
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["ok"] is True
    assert result["title"] == "T"
    assert len(result["text"]) <= 501  # 截断后补一个省略号
    assert result["truncated"] is True


def _fetch_once(html: str, *, max_chars: int | None = None) -> dict:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=html,
        )

    arguments: dict = {"url": "https://example.com/page"}
    if max_chars is not None:
        arguments["max_chars"] = max_chars
    return _run(run_web_tool(WEB_FETCH_TOOL, arguments, transport=httpx.MockTransport(handler)))


def test_fetch_returns_evidence_fields_for_research():
    """调研证据表要靠这两个字段：抓取时间是服务端给的，指纹对正文取。"""
    html = "<html><head><title>T</title></head><body><p>2026 年市场规模约 120 亿元。</p></body></html>"
    result = _fetch_once(html)

    assert result["requested_url"] == "https://example.com/page"
    assert result["final_url"] == result["url"]

    # fetched_at 是带时区的 ISO 时间，且就在刚才
    from datetime import UTC, datetime

    fetched = datetime.fromisoformat(result["fetched_at"])
    assert fetched.tzinfo is not None
    assert abs((datetime.now(UTC) - fetched).total_seconds()) < 60

    # 指纹对**返回的正文**取，可复算
    import hashlib

    assert result["content_sha256"] == hashlib.sha256(result["text"].encode("utf-8")).hexdigest()


def test_fetch_fingerprint_follows_the_returned_text_not_the_html():
    """脚本/样式这类被丢弃的部分变了 → 指纹不变；正文变了 → 指纹变。"""
    body = "<p>核心事实：毛利率 42%。</p>"
    first = _fetch_once(f"<html><body><script>var tracker='a'</script>{body}</body></html>")
    second = _fetch_once(f"<html><body><script>var tracker='b'</script>{body}</body></html>")
    changed = _fetch_once("<html><body><p>核心事实：毛利率 45%。</p></body></html>")

    assert first["content_sha256"] == second["content_sha256"]
    assert first["content_sha256"] != changed["content_sha256"]


def test_fetch_accepts_no_client_supplied_timestamp_or_hash():
    """模型不能把时间/指纹塞进参数——schema 只有 url 与 max_chars。"""
    from app.services.tooling.web_tools import _FETCH_SCHEMA

    assert set(_FETCH_SCHEMA["properties"]) == {"url", "max_chars"}
    assert _FETCH_SCHEMA.get("additionalProperties") is False


def test_fetch_rejects_private_and_loopback_hosts():
    with pytest.raises(AppError) as exc:
        _run(run_web_tool(WEB_FETCH_TOOL, {"url": "http://127.0.0.1:8000/admin"}))
    assert "私网" in exc.value.message or "环回" in exc.value.message


def test_fetch_rejects_non_http_scheme():
    with pytest.raises(AppError) as exc:
        _run(run_web_tool(WEB_FETCH_TOOL, {"url": "file:///etc/passwd"}))
    assert exc.value.code == "validation_error"


def test_ensure_web_tools_registers_fetch_only_without_search(client, monkeypatch):
    monkeypatch.setattr(settings, "web_search_provider", "")
    monkeypatch.setattr(settings, "web_search_api_key", "")

    with SessionLocal() as db:
        registered = ensure_web_tools(db)
        db.commit()
    assert registered == [WEB_FETCH_TOOL]

    # 幂等：第二次调用不重复建行，也不覆盖管理员改过的定义
    with SessionLocal() as db:
        assert ensure_web_tools(db) == []


def test_ensure_web_tools_registers_search_when_configured(client, monkeypatch):
    _configure_search(monkeypatch)

    with SessionLocal() as db:
        registered = ensure_web_tools(db)
        db.commit()

    assert set(registered) == {WEB_FETCH_TOOL, WEB_SEARCH_TOOL}


def test_web_tools_are_default_allowed():
    assert {WEB_SEARCH_TOOL, WEB_FETCH_TOOL} <= DEFAULT_ALLOWED_TOOLS


def test_zero_hit_memory_search_tells_model_to_switch_channel(client, agent):
    with SessionLocal() as db:
        result = _run(
            run_memory_tool(
                MEMORY_SEARCH_TOOL,
                {"query": "绝对不存在的关键词-zzz"},
                db=db,
                agent_id=agent["id"],
            )
        )

    assert result["count"] == 0
    assert "web_search" in result["hint"]


def test_search_result_payload_is_json_serializable(monkeypatch):
    """工具结果要走 `json.dumps` 才能落库 —— 别混进 dataclass。"""
    _configure_search(monkeypatch)
    result = _run(
        run_web_tool(
            WEB_SEARCH_TOOL,
            {"query": "x"},
            transport=_json_transport({"results": [{"title": "t", "url": "https://t.example", "content": "c"}]}),
        )
    )
    assert json.loads(json.dumps(result, ensure_ascii=False))["count"] == 1

# ---------------------------------------------------------------------------
# 租户级配置：provider / endpoint 走运行时设置，密钥走 Secret（不重启即生效）
# ---------------------------------------------------------------------------


@pytest.fixture
def search_secret(client, monkeypatch):
    """配一把可用的 SECRETS_KEY，并把搜索密钥写进本租户的 Secret。"""
    import base64

    from app.services.governance import secrets

    monkeypatch.setattr(settings, "secrets_key", base64.b64encode(b"k" * 32).decode())
    with SessionLocal() as db:
        secrets.upsert_secret(db, name=SEARCH_KEY_SECRET, value="secret-key")
        db.commit()


def test_search_key_prefers_the_tenant_secret(search_secret, monkeypatch):
    from app.services.tooling.web_tools import search_key

    monkeypatch.setattr(settings, "web_search_api_key", "env-key")
    with SessionLocal() as db:
        assert search_key(db) == "secret-key"
    # 没有 db 的调用方（健康检查 / 单元测试）仍然读环境变量
    assert search_key(None) == "env-key"


def test_runtime_setting_change_registers_web_search(client, monkeypatch, search_secret):
    """在设置页改 provider，工具页立刻出现 web_search——不用改 .env、不用重启。"""
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    monkeypatch.setattr(settings, "web_search_api_key", "")

    response = client.put("/api/v1/runtime-settings/web_search_provider", json={"value": "tavily"})
    assert response.status_code == 200, response.text

    names = {item["name"] for item in client.get("/api/v1/tools", params={"limit": 200}).json()["items"]}
    assert WEB_SEARCH_TOOL in names


def test_runtime_setting_without_a_secret_keeps_the_tool_hidden(client, monkeypatch):
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    monkeypatch.setattr(settings, "web_search_api_key", "")

    assert client.put(
        "/api/v1/runtime-settings/web_search_provider", json={"value": "tavily"}
    ).status_code == 200

    names = {item["name"] for item in client.get("/api/v1/tools", params={"limit": 200}).json()["items"]}
    assert WEB_SEARCH_TOOL not in names


def test_unknown_provider_is_rejected(client, monkeypatch):
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    response = client.put("/api/v1/runtime-settings/web_search_provider", json={"value": "nope"})
    assert response.status_code == 422
