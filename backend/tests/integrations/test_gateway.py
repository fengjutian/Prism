"""AI 网关：路由 / 韧性 / 配额。

不打真上游：HTTP 层用 `httpx.MockTransport` 拦截。
断言的是**行为**——发了几个请求、打到哪个 URL、退避多久、额度怎么记——
而不是「代码里有没有某个分支」。

三个边界是这个功能最容易出错的地方，单独盯住：

1. **重试只能发生在首 token 之前**。吐过字之后再重试，客户端会看到重复内容；
2. **配额是事前预留**，不是事后统计——并发下必须恰好卡在上限上；
3. **作用域要回退**。没有 key 的内部调用（定时任务、记忆提炼）落到租户配额，
   而不是「无配额放行」。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.config import FallbackConfig, ProviderConfig, RouteConfig, settings
from app.core.errors import AppError, ErrorCode
from app.core.model_capabilities import ModelCapabilities
from app.db.session import SessionLocal
from app.models.entities import QuotaLedger, QuotaLimit, QuotaReservation, Run, now_utc
from app.services.model_providers import gateway as gateway_module
from app.services.model_providers import gateway as module
from app.services.model_providers.circuit import InProcessCircuitBreaker
from app.services.model_providers.gateway import Gateway, _backoff_seconds
from app.services.model_providers.model_connection import require_vision_route
from app.services.model_providers.model_gateway import ModelReply, ReasoningDelta, StreamDone, TextDelta
from app.services.model_providers.registry import build_registry, get_registry, reset_registry
from app.services.usage_reporting.quota import (
    QuotaScope,
    drain_expired_reservations,
    release,
    reserve,
    settle,
)

# ----------------------------------------------------------------------
# 辅助
# ----------------------------------------------------------------------


def _sse(text: str, usage: dict | None = None) -> bytes:
    """构造一段 OpenAI 兼容的 SSE 响应体。"""
    chunks = [{"choices": [{"delta": {"content": text[start : start + 8]}}]} for start in range(0, len(text), 8)]
    tail: dict = {"choices": [{"delta": {}}]}
    if usage:
        tail["usage"] = usage
    chunks.append(tail)
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return (body + "data: [DONE]\n\n").encode()


class _BrokenStream(httpx.AsyncByteStream):
    """先吐一段内容再断——模拟「首 token 之后上游挂了」。"""

    def __init__(self, first: bytes) -> None:
        self._first = first

    async def __aiter__(self):
        yield self._first
        raise httpx.ReadError("upstream died mid-stream")


class Recorder:
    """记录每个请求，并按 URL 与次数返回响应。"""

    def __init__(self, handler) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []
        self.counts: dict[str, int] = {}

    def transport(self) -> httpx.MockTransport:
        async def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            key = str(request.url)
            index = self.counts.get(key, 0)
            self.counts[key] = index + 1
            return self.handler(request, index)

        return httpx.MockTransport(handle)

    @property
    def urls(self) -> list[str]:
        return [str(request.url) for request in self.requests]


def _ok(text: str = "hello", usage: dict | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=_sse(text, usage),
    )


def _status(code: int, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(code, headers=headers or {}, content=b'{"error":"boom"}')


def _broken_after_first_chunk() -> httpx.Response:
    """200 + 先吐一段内容再断——模拟「首 token 之后上游挂了」。"""
    chunk = json.dumps({"choices": [{"delta": {"content": "部分"}}]}).encode()
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        stream=_BrokenStream(b"data: " + chunk + b"\n\n"),
    )


def _provider(base_url: str) -> ProviderConfig:
    return ProviderConfig(kind="openai_compatible", base_url=base_url, api_key="sk-test-key-123456")


def _configure(monkeypatch, providers, routes) -> None:
    monkeypatch.setattr(settings, "model_providers", providers)
    monkeypatch.setattr(settings, "model_routes", routes)
    reset_registry()


async def _collect(gateway: Gateway, model: str = "m-1", messages: list[dict] | None = None):
    events = []
    async for event in gateway.stream(
        model=model,
        messages=messages or [{"role": "user", "content": "hi"}],
    ):
        events.append(event)
    return events


def _text_of(events) -> str:
    return "".join(event.text for event in events if isinstance(event, TextDelta))


def _reply_of(events):
    for event in reversed(events):
        if isinstance(event, StreamDone):
            return event.reply
    return None


def _set_limit(
    *,
    scope_type: str = "tenant",
    scope_id: str = "default",
    window_kind: str = "day",
    limit_tokens: int = 1000,
) -> None:
    with SessionLocal() as db:
        db.add(
            QuotaLimit(
                scope_type=scope_type,
                scope_id=scope_id,
                window_kind=window_kind,
                limit_tokens=limit_tokens,
            )
        )
        db.commit()


def _ledger() -> QuotaLedger | None:
    with SessionLocal() as db:
        return db.scalar(select(QuotaLedger))


# ----------------------------------------------------------------------
# P0 路由
# ----------------------------------------------------------------------


def test_route_prefers_exact_over_prefix_over_wildcard(monkeypatch):
    _configure(
        monkeypatch,
        {
            "a": _provider("https://a.example/v1"),
            "b": _provider("https://b.example/v1"),
            "c": _provider("https://c.example/v1"),
        },
        [
            RouteConfig(match="gpt-4o*", provider="a"),
            RouteConfig(match="gpt-4o-mini", provider="b"),
            RouteConfig(match="*", provider="c"),
        ],
    )
    registry = get_registry()
    assert registry.route_for("gpt-4o-mini").provider == "b"
    assert registry.route_for("gpt-4o-large").provider == "a"
    assert registry.route_for("完全未知的模型").provider == "c"


def test_route_can_rewrite_the_upstream_model(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="gpt-4o*", provider="a", model="gpt-4o-mini")],
    )
    candidate = get_registry().candidates("gpt-4o")[0]
    assert candidate.upstream_model == "gpt-4o-mini"


def test_route_without_model_passes_the_logical_id_through(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a")],
    )
    assert get_registry().candidates("qwen-plus")[0].upstream_model == "qwen-plus"


def test_unknown_provider_in_route_fails_at_build_time():
    with pytest.raises(AppError) as excinfo:
        build_registry(
            {"a": _provider("https://a.example/v1")},
            [RouteConfig(match="*", provider="does-not-exist")],
        )
    assert excinfo.value.status_code == 500


def test_empty_provider_config_keeps_the_legacy_single_upstream(monkeypatch):
    monkeypatch.setattr(settings, "model_providers", {})
    monkeypatch.setattr(settings, "model_routes", [])
    reset_registry()
    registry = get_registry()
    assert registry.provider_ids() == ("default",)
    candidates = registry.candidates("任何模型")
    assert len(candidates) == 1
    # 兼容路径的 provider 由外部注入（测试替换 get_model_provider）
    assert candidates[0].spec.legacy is True


def test_logical_models_go_to_different_upstreams(monkeypatch):
    _configure(
        monkeypatch,
        {
            "openai": _provider("https://api.openai.com/v1"),
            "dashscope": _provider("https://dashscope.aliyuncs.com/compatible-mode/v1"),
        },
        [
            RouteConfig(match="gpt-4o*", provider="openai"),
            RouteConfig(match="qwen*", provider="dashscope"),
        ],
    )
    recorder = Recorder(lambda request, index: _ok("x"))
    gateway = Gateway(transport=recorder.transport())
    asyncio.run(_collect(gateway, "gpt-4o-mini"))
    asyncio.run(_collect(gateway, "qwen-plus"))
    assert recorder.urls[0].startswith("https://api.openai.com/v1/")
    assert recorder.urls[1].startswith("https://dashscope.aliyuncs.com/")


# ----------------------------------------------------------------------
# P1 韧性
# ----------------------------------------------------------------------


def test_retries_before_the_first_token_and_the_client_sees_one_copy(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a")],
    )
    recorder = Recorder(lambda request, index: _status(503) if index == 0 else _ok("hello"))
    gateway = Gateway(transport=recorder.transport())
    events = asyncio.run(_collect(gateway))
    assert _text_of(events) == "hello"
    assert len(recorder.requests) == 2


@pytest.mark.parametrize("slow_attempts", [0, 1, 2])
def test_first_response_deadline(monkeypatch, slow_attempts):
    _configure(monkeypatch, {"a": _provider("https://a.example/v1")}, [RouteConfig(match="*", provider="a")])
    monkeypatch.setattr(gateway_module, "FIRST_RESPONSE_SECONDS", 0.02)
    monkeypatch.setattr(settings, "model_retry_max_attempts", 4)
    calls = []

    async def respond(request):
        calls.append(request)
        if len(calls) <= slow_attempts:
            await asyncio.sleep(1)
        return _ok("hello")

    gateway = Gateway(transport=httpx.MockTransport(respond))
    if slow_attempts == 2:
        with pytest.raises(AppError) as error:
            asyncio.run(_collect(gateway))
        assert error.value.code == ErrorCode.MODEL_TIMEOUT
        assert "自动重试一次" in error.value.message
    else:
        assert _text_of(asyncio.run(_collect(gateway))) == "hello"
    assert len(calls) == min(2, slow_attempts + 1)


def test_agent_turn_reports_first_timeout_and_bounds_retries(monkeypatch):
    _configure(monkeypatch, {"a": _provider("https://a.example/v1")}, [RouteConfig(match="*", provider="a")])
    monkeypatch.setattr(gateway_module, "FIRST_RESPONSE_SECONDS", 0.02)
    monkeypatch.setattr(settings, "model_retry_max_attempts", 4)
    calls = []
    notices = []

    async def respond(request):
        calls.append(request)
        await asyncio.sleep(1)
        return _ok("late")

    async def collect():
        gateway = Gateway(transport=httpx.MockTransport(respond))
        async for event in gateway.stream(
            model="m-1", messages=[{"role": "user", "content": "hi"}], failover_on_timeout=True, notify_retry=True
        ):
            notices.append(event.kind)

    with pytest.raises(AppError) as error:
        asyncio.run(collect())
    assert error.value.code == ErrorCode.MODEL_TIMEOUT
    assert len(calls) == 2
    assert notices == ["timeout"]


def test_agent_turn_uses_configured_total_deadline(monkeypatch):
    _configure(monkeypatch, {"a": _provider("https://a.example/v1")}, [RouteConfig(match="*", provider="a")])
    monkeypatch.setattr(settings, "model_request_deadline_seconds", 300)
    gateway = Gateway()
    remaining = []

    class Capture:
        async def stream(self, **kwargs):
            remaining.append(gateway._deadline_at - time.monotonic())
            yield StreamDone(ModelReply(text="ok"))

    monkeypatch.setattr(gateway, "_provider_for", lambda candidate: Capture())

    async def run():
        async for _ in gateway.stream(
            model="m-1",
            messages=[{"role": "user", "content": "hi"}],
            failover_on_timeout=True,
            notify_retry=True,
        ):
            pass

    asyncio.run(run())
    assert remaining and remaining[0] > 200


def test_stalled_generation_times_out_without_replaying_partial_output(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1"), "b": _provider("https://b.example/v1")},
        [RouteConfig(match="*", provider="a", fallbacks=[FallbackConfig(provider="b", model="b")])],
    )
    original = module.runtime_config.get_setting
    monkeypatch.setattr(
        module.runtime_config, "get_setting", lambda k: 0.03 if k == "model_idle_timeout_seconds" else original(k)
    )
    monkeypatch.setattr(settings, "model_request_deadline_seconds", 10)
    calls = []

    class Stalled:
        async def stream(self, **kwargs):
            calls.append(kwargs["model"])
            yield TextDelta("partial")
            await asyncio.sleep(1)
            raise AssertionError("idle timeout did not fire")

    gateway = Gateway()
    monkeypatch.setattr(gateway, "_provider_for", lambda candidate: Stalled())

    async def run():
        async for _ in gateway.stream(
            model="m-1", messages=[{"role": "user", "content": "hi"}], failover_on_timeout=True
        ):
            pass

    with pytest.raises(AppError) as err:
        asyncio.run(run())
    assert err.value.code == ErrorCode.MODEL_TIMEOUT
    assert err.value.details["idle_timeout"] is True
    assert len(calls) == 1


def test_generation_can_outlast_first_response_timer(monkeypatch):
    _configure(monkeypatch, {"a": _provider("https://a.example/v1")}, [RouteConfig(match="*", provider="a")])
    monkeypatch.setattr(gateway_module, "FIRST_RESPONSE_SECONDS", 0.02)

    class SlowGeneration:
        async def stream(self, **kwargs):
            yield ReasoningDelta("thinking")
            await asyncio.sleep(0.06)
            yield TextDelta("hello")
            yield StreamDone(ModelReply(text="hello"))

    gateway = Gateway()
    monkeypatch.setattr(gateway, "_provider_for", lambda candidate: SlowGeneration())
    assert _text_of(asyncio.run(_collect(gateway))) == "hello"


def test_chat_timeout_switches_to_configured_candidate_before_output(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1"), "b": _provider("https://b.example/v1")},
        [RouteConfig(match="*", provider="a", fallbacks=[FallbackConfig(provider="b", model="b-model")])],
    )
    recorder = Recorder(
        lambda request, index: _status(504) if request.url.host == "a.example" else _ok("recovered")
    )
    gateway = Gateway(transport=recorder.transport())

    async def collect():
        return [
            event
            async for event in gateway.stream(
                model="m-1", messages=[{"role": "user", "content": "hi"}], failover_on_timeout=True
            )
        ]

    assert _text_of(asyncio.run(collect())) == "recovered"
    assert len(recorder.requests) == 2
    assert recorder.urls[1].startswith("https://b.example/")


def test_timeout_does_not_retry_or_fall_back(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1"), "b": _provider("https://b.example/v1")},
        [RouteConfig(match="*", provider="a", fallbacks=[FallbackConfig(provider="b", model="b-model")])],
    )
    recorder = Recorder(lambda request, index: _status(504) if index == 0 else _ok("unexpected retry"))
    gateway = Gateway(transport=recorder.transport())
    with pytest.raises(AppError) as error:
        asyncio.run(_collect(gateway))
    assert error.value.code == ErrorCode.MODEL_TIMEOUT
    assert len(recorder.requests) == 1


def test_does_not_retry_after_the_first_token(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a")],
    )
    recorder = Recorder(lambda request, index: _broken_after_first_chunk())
    gateway = Gateway(transport=recorder.transport())
    with pytest.raises(AppError):
        asyncio.run(_collect(gateway))
    # 首 token 之后失败：只发过一次请求，不重试、也不换上游
    assert len(recorder.requests) == 1


def test_client_error_is_not_retried(monkeypatch):
    """401 是配置错（key 错了），重试只会把问题拖成超时。"""
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a")],
    )
    recorder = Recorder(lambda request, index: _status(401))
    gateway = Gateway(transport=recorder.transport())
    with pytest.raises(AppError):
        asyncio.run(_collect(gateway))
    assert len(recorder.requests) == 1


def test_stream_options_negotiation_is_not_a_retry(monkeypatch):
    """上游不认 stream_options 时，provider 内部去掉它再试一次。

    这是**同一个 candidate 内的协议协商**，不算一次网关尝试：
    两次 HTTP 请求，对应一次尝试——所以网关不会退避、也不会换上游。
    """
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a")],
    )
    recorder = Recorder(lambda request, index: _status(400))
    gateway = Gateway(transport=recorder.transport())
    with pytest.raises(AppError):
        asyncio.run(_collect(gateway))
    # 两次请求都打到了同一个上游：协议协商 + 真实失败，没有换过上游
    assert len(recorder.requests) == 2
    assert len({str(request.url) for request in recorder.requests}) == 1


def test_retry_after_is_capped_at_five_seconds():
    exc = AppError(
        ErrorCode.MODEL_PROVIDER_ERROR,
        "rate limited",
        status_code=502,
        details={"provider_status": 429, "retry_after": 600},
    )
    assert _backoff_seconds(0, exc) == 5.0


def test_rate_limited_request_retries_after_backoff(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a")],
    )
    recorder = Recorder(lambda request, index: _status(429, {"retry-after": "0"}) if index == 0 else _ok("ok now"))
    gateway = Gateway(transport=recorder.transport())
    events = asyncio.run(_collect(gateway))
    assert _text_of(events) == "ok now"
    assert len(recorder.requests) == 2


def test_falls_back_to_the_next_candidate(monkeypatch):
    _configure(
        monkeypatch,
        {
            "a": _provider("https://a.example/v1"),
            "b": _provider("https://b.example/v1"),
        },
        [
            RouteConfig(
                match="*",
                provider="a",
                fallbacks=[FallbackConfig(provider="b", model="b-model")],
            )
        ],
    )
    recorder = Recorder(lambda request, index: _status(500) if "a.example" in str(request.url) else _ok("from b"))
    gateway = Gateway(transport=recorder.transport())
    events = asyncio.run(_collect(gateway))
    assert _text_of(events) == "from b"
    reply = _reply_of(events)
    assert reply is not None
    assert reply.provider_id == "b"
    assert recorder.urls[0].startswith("https://a.example/v1/")
    assert recorder.urls[-1].startswith("https://b.example/v1/")


def _image_messages() -> list[dict]:
    return [
        {
            "role": "user",
            "content": "描述这张图",
            "image_urls": ["data:image/png;base64,AAA"],
        }
    ]


def test_vision_precheck_accepts_a_fallback_that_supports_vision(monkeypatch):
    _configure(
        monkeypatch,
        {
            "a": ProviderConfig(kind="ollama", base_url="http://a.example:11434"),
            "b": _provider("https://b.example/v1"),
        },
        [
            RouteConfig(
                match="*",
                provider="a",
                model="a-model",
                fallbacks=[FallbackConfig(provider="b", model="b-model")],
            )
        ],
    )
    monkeypatch.setattr(settings, "model_capabilities", {"b-model": ModelCapabilities(vision=True)})
    require_vision_route("m-1")


def test_vision_request_skips_a_primary_that_cannot_take_images(monkeypatch):
    _configure(
        monkeypatch,
        {
            "a": ProviderConfig(kind="ollama", base_url="http://a.example:11434"),
            "b": _provider("https://b.example/v1"),
        },
        [
            RouteConfig(
                match="*",
                provider="a",
                model="a-model",
                fallbacks=[FallbackConfig(provider="b", model="b-model")],
            )
        ],
    )
    monkeypatch.setattr(settings, "model_capabilities", {"b-model": ModelCapabilities(vision=True)})
    recorder = Recorder(lambda request, index: _ok("from b"))
    gateway = Gateway(transport=recorder.transport())
    events = asyncio.run(_collect(gateway, messages=_image_messages()))

    assert _text_of(events) == "from b"
    assert [url for url in recorder.urls if "a.example" in url] == []
    assert all("b.example" in url for url in recorder.urls)


def test_context_request_skips_a_primary_whose_window_is_too_small(monkeypatch):
    _configure(
        monkeypatch,
        {
            "a": _provider("https://a.example/v1"),
            "b": _provider("https://b.example/v1"),
        },
        [
            RouteConfig(
                match="*",
                provider="a",
                model="small-model",
                fallbacks=[FallbackConfig(provider="b", model="big-model")],
            )
        ],
    )
    monkeypatch.setattr(
        settings,
        "model_capabilities",
        {"small-model": ModelCapabilities(max_input_tokens=1)},
    )
    recorder = Recorder(lambda request, index: _ok("from b"))
    gateway = Gateway(transport=recorder.transport())
    events = asyncio.run(_collect(gateway))

    assert _text_of(events) == "from b"
    assert [url for url in recorder.urls if "a.example" in url] == []
    assert all("b.example" in url for url in recorder.urls)


def test_no_candidate_matches_the_input_window_reports_a_clear_error(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a", model="small-model")],
    )
    monkeypatch.setattr(
        settings,
        "model_capabilities",
        {"small-model": ModelCapabilities(max_input_tokens=1)},
    )
    recorder = Recorder(lambda request, index: _ok("should not run"))
    gateway = Gateway(transport=recorder.transport())
    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(gateway))

    assert excinfo.value.status_code == 413
    assert "上下文" in excinfo.value.message
    assert recorder.requests == []


def test_vision_request_without_any_vision_candidate_reports_a_clear_error(monkeypatch):
    _configure(
        monkeypatch,
        {"a": ProviderConfig(kind="ollama", base_url="http://a.example:11434")},
        [RouteConfig(match="*", provider="a", model="a-model")],
    )
    monkeypatch.setattr(settings, "model_capabilities", {})
    recorder = Recorder(lambda request, index: _ok("should not run"))
    gateway = Gateway(transport=recorder.transport())
    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(gateway, messages=_image_messages()))

    assert excinfo.value.status_code == 422
    assert "图片" in excinfo.value.message
    assert recorder.requests == []


def test_circuit_opens_and_then_skips_the_candidate(monkeypatch):
    _configure(
        monkeypatch,
        {
            "a": _provider("https://a.example/v1"),
            "b": _provider("https://b.example/v1"),
        },
        [
            RouteConfig(
                match="*",
                provider="a",
                fallbacks=[FallbackConfig(provider="b", model="b-model")],
            )
        ],
    )
    breaker = InProcessCircuitBreaker(window_seconds=30, min_samples=2, error_rate=0.5, cooldown_seconds=60)
    recorder = Recorder(lambda request, index: _status(503) if "a.example" in str(request.url) else _ok("from b"))
    gateway = Gateway(transport=recorder.transport(), breaker=breaker)

    # 第一次：主上游失败（重试一次），累计 2 次失败 → 熔断打开
    asyncio.run(_collect(gateway))
    primary_hits = len([url for url in recorder.urls if "a.example" in url])
    assert primary_hits == 2

    # 第二次：主上游被熔断跳过，直接走 fallback
    events = asyncio.run(_collect(gateway))
    assert _text_of(events) == "from b"
    assert len([url for url in recorder.urls if "a.example" in url]) == primary_hits


def test_all_candidates_open_returns_503(monkeypatch):
    _configure(
        monkeypatch,
        {"a": _provider("https://a.example/v1")},
        [RouteConfig(match="*", provider="a")],
    )
    breaker = InProcessCircuitBreaker(window_seconds=30, min_samples=1, error_rate=0.5, cooldown_seconds=60)
    recorder = Recorder(lambda request, index: _status(503))
    gateway = Gateway(transport=recorder.transport(), breaker=breaker)

    # 第一次：失败并打开熔断
    with pytest.raises(AppError):
        asyncio.run(_collect(gateway))
    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(gateway))
    assert excinfo.value.code == ErrorCode.MODEL_UNAVAILABLE
    assert excinfo.value.status_code == 503


def test_unknown_model_without_a_route_is_reported(monkeypatch):
    _configure(monkeypatch, {}, [])
    reset_registry()
    # 配置为空 = 兼容路径，任何模型都落到默认上游
    gateway = Gateway()
    events = asyncio.run(_collect(gateway, "whatever"))
    assert events  # Mock provider 正常返回


# ----------------------------------------------------------------------
# P2 配额
# ----------------------------------------------------------------------


def test_settle_releases_the_difference_between_reserved_and_actual():
    _set_limit(limit_tokens=1000)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    with SessionLocal() as db:
        reservation = reserve(db, scope, est_tokens=100, run_id="run-diff")
        assert reservation is not None
        settle(db, reservation, actual_tokens=40)
        db.commit()
    ledger = _ledger()
    assert ledger is not None
    assert ledger.reserved_tokens == 0
    assert ledger.consumed_tokens == 40


def test_settle_without_usage_is_charged_the_reserved_amount():
    """模型没上报 usage：按预留额保守记账，不能当 0。"""
    _set_limit(limit_tokens=1000)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    with SessionLocal() as db:
        reservation = reserve(db, scope, est_tokens=100, run_id="run-nousage")
        settle(db, reservation, actual_tokens=None)
        db.commit()
    ledger = _ledger()
    assert ledger is not None
    assert ledger.consumed_tokens == 100


def test_release_gives_the_whole_reservation_back():
    _set_limit(limit_tokens=1000)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    with SessionLocal() as db:
        reservation = reserve(db, scope, est_tokens=100, run_id="run-release")
        release(db, reservation)
        db.commit()
    ledger = _ledger()
    assert ledger is not None
    assert ledger.reserved_tokens == 0
    assert ledger.consumed_tokens == 0


def test_expired_reservations_are_reclaimed():
    """进程崩了的时候预留没人结算，额度会被永久占住——必须有兜底回收。"""
    _set_limit(limit_tokens=1000)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    with SessionLocal() as db:
        reservation = reserve(db, scope, est_tokens=100, run_id="run-expired")
        db.commit()
    with SessionLocal() as db:
        row = db.get(QuotaReservation, reservation)
        row.expires_at = now_utc() - timedelta(seconds=1)
        db.commit()

    assert drain_expired_reservations() == 1
    ledger = _ledger()
    assert ledger is not None
    assert ledger.reserved_tokens == 0
    with SessionLocal() as db:
        assert db.get(QuotaReservation, reservation).state == "expired"


def test_scope_falls_back_to_the_tenant_when_there_is_no_key():
    """key_id is None 的内部调用不能变成「无配额放行」。"""
    _set_limit(scope_type="tenant", scope_id="default", limit_tokens=1000)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    with SessionLocal() as db:
        reservation = reserve(db, scope, est_tokens=10, run_id="run-internal")
        assert reservation is not None
        db.commit()
    ledger = _ledger()
    assert ledger is not None
    assert ledger.scope_type == "tenant"


def test_quota_scope_chain_places_user_between_key_and_agent():
    scope = QuotaScope(key_id="key-1", user_id="user-1", agent_id="agent-1", tenant_id="default")
    assert [scope_type for scope_type, _ in scope.chain()] == [
        "key",
        "user",
        "agent",
        "tenant",
        "global",
    ]


def test_user_quota_is_shared_by_multiple_keys():
    """同一个人换一把 API Key，不能绕开「人」这一层额度。"""
    _set_limit(scope_type="user", scope_id="user-1", limit_tokens=10)
    first = QuotaScope(key_id="key-1", user_id="user-1", tenant_id="default")
    second = QuotaScope(key_id="key-2", user_id="user-1", tenant_id="default")
    with SessionLocal() as db:
        assert reserve(db, first, est_tokens=5, run_id="run-user-key-1") is not None
        db.commit()
    with SessionLocal() as db:
        assert reserve(db, second, est_tokens=5, run_id="run-user-key-2") is not None
        db.commit()
    with SessionLocal() as db:
        with pytest.raises(AppError) as excinfo:
            reserve(db, second, est_tokens=1, run_id="run-user-key-3")
        assert excinfo.value.code == ErrorCode.QUOTA_EXCEEDED
    ledger = _ledger()
    assert ledger is not None
    assert ledger.scope_type == "user"
    assert ledger.scope_id == "user-1"
    assert ledger.reserved_tokens == 10


def test_concurrent_reserve_respects_the_limit():
    """20 个并发预留、上限 10：恰好 10 个成功。

    「先查后写」在这个场景下会放行 20 个——并发正确性必须由数据库给。

    SQLite 只有一个写者，并发写会撞 "database is locked"；
    那是**存储层的排队**，不是配额拒绝，所以撞上了要重试，
    不能算成「被配额拒绝」。
    """
    _set_limit(limit_tokens=10)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    barrier = threading.Barrier(20)
    results: list[tuple[str, object]] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        barrier.wait()
        outcome: tuple[str, object] = ("error", "no attempt")
        for _attempt in range(5):
            try:
                with SessionLocal() as db:
                    rid = reserve(db, scope, est_tokens=1, run_id=f"run-concurrent-{index}")
                    db.commit()
                outcome = ("ok", rid)
                break
            except AppError as exc:
                outcome = ("denied", exc.code)
                break
            except OperationalError:
                # SQLite 写锁排队：退避后重试
                outcome = ("retry", None)
                time.sleep(0.05)
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    ok = [item for item in results if item[0] == "ok"]
    denied = [item for item in results if item[0] == "denied"]
    errors = [item for item in results if item[0] not in {"ok", "denied"}]
    assert not errors, f"预留出现了意外错误：{errors}"
    assert len(ok) == 10, f"成功 {len(ok)} 个，应当恰好 10 个"
    assert len(denied) == 10
    assert all(item[1] == ErrorCode.QUOTA_EXCEEDED for item in denied)


def test_quota_blocks_the_call_when_exceeded():
    _set_limit(limit_tokens=10)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    with SessionLocal() as db:
        reserve(db, scope, est_tokens=10, run_id="run-fill")
        db.commit()
    with SessionLocal() as db:
        with pytest.raises(AppError) as excinfo:
            reserve(db, scope, est_tokens=1, run_id="run-over")
        assert excinfo.value.code == ErrorCode.QUOTA_EXCEEDED
        assert excinfo.value.status_code == 429


def test_the_same_run_is_counted_once_for_runs():
    """HITL 挂起后续跑同一个 run：运行数只记一次，token 照常按次预留。"""
    _set_limit(scope_type="tenant", scope_id="default", limit_tokens=1000)
    scope = QuotaScope(key_id=None, agent_id=None, tenant_id="default")
    with SessionLocal() as db:
        first = reserve(db, scope, est_tokens=10, run_id="run-same")
        second = reserve(db, scope, est_tokens=10, run_id="run-same")
        assert first and second
        db.commit()
    ledger = _ledger()
    assert ledger is not None
    assert ledger.reserved_runs == 1
    assert ledger.reserved_tokens == 20


# ----------------------------------------------------------------------
# P2 集成：调用方接入
# ----------------------------------------------------------------------


def test_agent_run_is_counted_against_the_quota(client, conversation):
    """一次运行会触发多次模型调用——配额要看得见每一次。"""
    _set_limit(scope_type="tenant", scope_id="default", limit_tokens=100000)
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )
    assert response.status_code == 200, response.text
    ledger = _ledger()
    assert ledger is not None
    assert ledger.consumed_tokens > 0


def test_memory_distillation_is_counted_against_the_quota(client, conversation):
    """记忆提炼没有 Run，也不经过 Agent 工具循环——它同样要计入配额。"""
    _set_limit(scope_type="tenant", scope_id="default", limit_tokens=100000)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "记住：项目代号是蓝鲸"},
    )
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "再说一次：项目代号是蓝鲸"},
    )
    response = client.post(f"/api/v1/conversations/{conversation['id']}/memories/distill")
    assert response.status_code == 200, response.text
    ledger = _ledger()
    assert ledger is not None
    assert ledger.consumed_tokens > 0


def test_runs_record_the_upstream_and_the_usage_source(client, conversation):
    _set_limit(scope_type="tenant", scope_id="default", limit_tokens=100000)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )
    with SessionLocal() as db:
        run = db.scalar(select(Run).order_by(Run.started_at.desc()))
        assert run is not None
        # 兼容路径的上游 id 是合成的 "default"
        assert run.provider_id == "default"
        # Mock provider 不上报 token → usage_source 是 reserved
        assert run.usage_source == "reserved"


# ----------------------------------------------------------------------
# P3 观测
# ----------------------------------------------------------------------


def test_gateway_providers_endpoint_masks_the_key(client, monkeypatch):
    _configure(
        monkeypatch,
        {"openai": _provider("https://api.openai.com/v1")},
        [RouteConfig(match="gpt-4o*", provider="openai")],
    )
    response = client.get("/api/v1/gateway/providers?model=gpt-4o-mini")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["providers"][0]["id"] == "openai"
    # 密钥只能给打码后的值
    assert body["providers"][0]["api_key"] == "sk-t***3456"
    assert body["matched"]["provider"] == "openai"


def test_gateway_providers_endpoint_requires_admin_permission(client, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    response = client.get("/api/v1/gateway/providers")
    assert response.status_code == 403


def test_usage_quota_endpoint_reports_the_current_window(client):
    _set_limit(scope_type="tenant", scope_id="default", limit_tokens=100)
    response = client.get("/api/v1/usage/quota")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["limit_tokens"] == 100
    assert body["used_tokens"] == 0
    assert body["resets_at"]


def test_quota_limits_can_be_managed_through_the_api(client):
    created = client.post(
        "/api/v1/gateway/quota/limits",
        json={
            "scope_type": "tenant",
            "scope_id": "default",
            "window_kind": "day",
            "limit_tokens": 4242,
        },
    )
    assert created.status_code == 201, created.text
    limit_id = created.json()["id"]

    listed = client.get("/api/v1/gateway/quota/limits")
    assert listed.status_code == 200
    assert any(item["id"] == limit_id for item in listed.json())

    deleted = client.delete(f"/api/v1/gateway/quota/limits/{limit_id}")
    assert deleted.status_code == 204
    assert not any(item["id"] == limit_id for item in client.get("/api/v1/gateway/quota/limits").json())


def test_quota_limit_api_accepts_user_scope(client):
    created = client.post(
        "/api/v1/gateway/quota/limits",
        json={
            "scope_type": "user",
            "scope_id": "user-1",
            "window_kind": "day",
            "limit_tokens": 4242,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["scope_type"] == "user"
    assert created.json()["scope_id"] == "user-1"


def test_usage_breakdown_can_split_by_provider(client, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )
    response = client.get("/api/v1/usage/breakdown?dimension=provider")
    assert response.status_code == 200, response.text
    keys = [item["key"] for item in response.json()]
    assert "default" in keys


def test_quota_error_is_safe_and_not_retried(monkeypatch):
    _configure(monkeypatch, {"a": _provider("https://a.example/v1")}, [RouteConfig(match="*", provider="a")])
    payload = {"error": {"code": "insufficient_quota", "message": "secret data sk-1234 test@example.org"}}
    recorder = Recorder(lambda request, index: httpx.Response(429, json=payload))
    with pytest.raises(AppError) as info:
        asyncio.run(_collect(Gateway(transport=recorder.transport())))
    assert len(recorder.requests) == 1
    assert info.value.details["provider_kind"] == "quota"
    assert "切换模型" in info.value.message
    assert "insufficient_quota" in info.value.message
    for private in ("secret", "sk-1234", "test@example.org"):
        assert private not in str(info.value.details) + info.value.message


def test_gateway_notifies_chat_before_rate_limit_sleep(monkeypatch):
    _configure(monkeypatch, {"a": _provider("https://a.example/v1")}, [RouteConfig(match="*", provider="a")])
    monkeypatch.setattr(settings, "model_retry_max_attempts", 2)
    recorder = Recorder(lambda request, index: _status(429, {"retry-after": "1"}) if index == 0 else _ok("ok"))
    gateway = Gateway(transport=recorder.transport())

    async def collect():
        events = []
        async for event in gateway.stream(
            model="m-1", messages=[{"role": "user", "content": "hi"}], notify_retry=True
        ):
            if not events:
                assert event.kind == "rate_limit"
                assert event.until_ms > time.time() * 1000
                assert len(recorder.requests) == 1
            events.append(event)
        return events

    assert _text_of(asyncio.run(collect())) == "ok"
    assert len(recorder.requests) == 2
