"""Ollama 管理面客户端：`/api/tags`、`/api/pull`、`/api/delete`。

**不依赖真装 Ollama**：全部走 `httpx.MockTransport` 打桩。
这正是「不引入 ollama Python SDK」的理由——SDK 不可 mock，
用它的测试就必须真的装一个 Ollama 才跑得动。
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.model_providers.ollama_manager import (
    OllamaManager,
    delete_model,
    list_installed_models,
    pull_model,
    validate_model_name,
)


def _manager(handler, *, base_url: str = "http://ollama.test") -> OllamaManager:
    return OllamaManager(transport=httpx.MockTransport(handler), base_url=base_url)


# ---------------------------------------------------------------------------
# GET /api/tags：已装模型列表
# ---------------------------------------------------------------------------


def test_tags_parses_installed_models(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/tags"
        payload = {
            "models": [
                {
                    "name": "qwen2.5:7b",
                    "model": "qwen2.5:7b",
                    "modified_at": "2026-01-01T00:00:00Z",
                    "size": 4661224676,
                    "digest": "sha256:abc",
                    "details": {
                        "format": "gguf",
                        "family": "qwen2",
                        "parameter_size": "7.6B",
                        "quantization_level": "Q4_K_M",
                    },
                },
                {"name": "llama3:latest", "size": 42},
            ]
        }
        return httpx.Response(200, json=payload)

    models = asyncio.run(list_installed_models(transport=httpx.MockTransport(handler)))

    assert [m.name for m in models] == ["qwen2.5:7b", "llama3:latest"]
    first = models[0]
    assert first.size_bytes == 4661224676
    assert first.digest == "sha256:abc"
    assert first.family == "qwen2"
    assert first.parameter_size == "7.6B"
    assert first.quantization_level == "Q4_K_M"
    # 缺字段就少给，不报错
    assert models[1].size_bytes == 42
    assert models[1].family == ""


def test_tags_tolerates_garbage_payload():
    assert asyncio.run(_manager(lambda _r: httpx.Response(200, json={})).list_models()) == []
    assert (
        asyncio.run(
            _manager(lambda _r: httpx.Response(200, json={"models": "not-a-list"})).list_models()
        )
        == []
    )


def test_tags_http_error_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"boom")

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_manager(handler).list_models())
    assert excinfo.value.status_code == 502
    assert "Ollama 返回 500" in excinfo.value.message


def test_tags_connection_error_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_manager(handler).list_models())
    assert excinfo.value.status_code == 502
    assert "无法连接 Ollama" in excinfo.value.message


def test_tags_non_json_body_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not json</html>")

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_manager(handler).list_models())
    assert excinfo.value.status_code == 502


# ---------------------------------------------------------------------------
# POST /api/pull：流式 NDJSON 进度
# ---------------------------------------------------------------------------


def _ndjson(lines: list[dict]) -> httpx.Response:
    return httpx.Response(
        200, content="\n".join(json.dumps(line) for line in lines).encode()
    )


def test_pull_streams_progress():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/pull"
        body = json.loads(request.content)
        assert body["model"] == "qwen2.5:7b"
        assert body["stream"] is True
        return _ndjson(
            [
                {"status": "pulling manifest"},
                {
                    "status": "pulling 8934d96d3f08",
                    "digest": "sha256:deadbeef",
                    "total": 1000,
                    "completed": 250,
                },
                {"status": "pulling 8934d96d3f08", "total": 1000, "completed": 900},
                {"status": "verifying sha256 digest"},
                {"status": "success"},
            ]
        )

    seen: list[tuple[str, int]] = []

    async def run() -> None:
        await _manager(handler).pull(
            "qwen2.5:7b", on_progress=lambda p: seen.append((p.status, p.percent))
        )

    asyncio.run(run())

    assert ("pulling 8934d96d3f08", 25) in seen
    assert ("pulling 8934d96d3f08", 90) in seen
    assert seen[-1][0] == "success"


def test_pull_reports_digest_and_byte_counts():
    def handler(_request: httpx.Request) -> httpx.Response:
        return _ndjson(
            [
                {
                    "status": "pulling x",
                    "digest": "sha256:deadbeef",
                    "total": 200,
                    "completed": 100,
                },
                {"status": "success"},
            ]
        )

    frames: list[object] = []

    async def run() -> None:
        await _manager(handler).pull("m", on_progress=frames.append)

    asyncio.run(run())
    assert frames[0].digest == "sha256:deadbeef"  # type: ignore[attr-defined]
    assert frames[0].total == 200  # type: ignore[attr-defined]
    assert frames[0].completed == 100  # type: ignore[attr-defined]


def test_pull_falls_back_to_percent_in_status():
    def handler(_request: httpx.Request) -> httpx.Response:
        return _ndjson([{"status": "pulling 42%"}, {"status": "success"}])

    seen: list[int] = []

    async def run() -> None:
        await _manager(handler).pull("m", on_progress=lambda p: seen.append(p.percent))

    asyncio.run(run())
    assert seen[0] == 42


def test_pull_skips_non_json_lines():
    def handler(_request: httpx.Request) -> httpx.Response:
        body = b"server log line\n" + json.dumps({"status": "success"}).encode()
        return httpx.Response(200, content=body)

    seen: list[str] = []

    async def run() -> None:
        await _manager(handler).pull("m", on_progress=lambda p: seen.append(p.status))

    asyncio.run(run())
    assert seen == ["success"]


def test_pull_error_frame_becomes_an_error():
    """Ollama 对「模型不存在」是 HTTP 200 + 流里一个 error 帧。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return _ndjson([{"error": "pull model manifest: file does not exist"}])

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_manager(handler).pull("nope:latest"))
    assert excinfo.value.status_code == 502
    assert "pull model manifest" in excinfo.value.message


def test_pull_http_error_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b'{"error":"not found"}')

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_manager(handler).pull("m"))
    assert excinfo.value.status_code == 502
    assert "Ollama 返回 404" in excinfo.value.message


def test_pull_without_success_is_a_failure():
    """流断了但没有 success 帧：下载没跑完，不能当成成功。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return _ndjson([{"status": "pulling x", "total": 100, "completed": 10}])

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_manager(handler).pull("m"))
    assert excinfo.value.status_code == 502
    assert "success" in excinfo.value.message


def test_pull_connection_error_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_manager(handler).pull("m"))
    assert excinfo.value.status_code == 502
    assert "无法连接 Ollama" in excinfo.value.message


def test_module_level_pull_model_uses_the_configured_base_url(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return _ndjson([{"status": "success"}])

    asyncio.run(pull_model("m", transport=httpx.MockTransport(handler)))
    assert seen == ["/api/pull"]


# ---------------------------------------------------------------------------
# DELETE /api/delete：删除已装模型
# ---------------------------------------------------------------------------


def test_delete_sends_the_model_name():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.url.path == "/api/delete"
        assert json.loads(request.content) == {"name": "qwen2.5:7b"}
        return httpx.Response(200, json={"status": "success"})

    asyncio.run(delete_model("qwen2.5:7b", transport=httpx.MockTransport(handler)))


def test_delete_http_error_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b'{"error":"model not found"}')

    with pytest.raises(AppError) as excinfo:
        asyncio.run(delete_model("m", transport=httpx.MockTransport(handler)))
    assert excinfo.value.status_code == 502
    assert "Ollama 返回 404" in excinfo.value.message


# ---------------------------------------------------------------------------
# 模型名校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "",
        "   ",
        "has space",
        "../escape",
        "a..b",
        "name\nwith-newline",
        "-starts-with-dash",
        "x" * 201,
    ],
)
def test_validate_model_name_rejects_bad_names(name):
    with pytest.raises(ValueError):
        validate_model_name(name)


@pytest.mark.parametrize(
    "name",
    ["qwen2.5:7b", "llama3", "library/llama3", "hf.co/user/model:Q4"],
)
def test_validate_model_name_accepts_normal_names(name):
    assert validate_model_name(name) == name


def test_missing_base_url_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "")

    with pytest.raises(AppError) as excinfo:
        asyncio.run(OllamaManager().list_models())
    assert excinfo.value.status_code == 424
