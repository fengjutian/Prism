"""token 口径：provider 捕获 usage、运行时累加、报表的覆盖范围。

三条主线：

1. **别把 usage 丢掉** —— OpenAI 兼容的流式 usage 在最后一个 chunk 里，
   而那个 chunk 的 `choices` 是空数组。放在 `if not choices: continue` 之后
   就会正好被丢掉，这里用回归测试钉住。
2. **别拿字符数冒充 token** —— 模型没上报就是缺数据（None），不是 0。
3. **别把部分上报当成全量** —— 报表要给出覆盖范围，不能只给一个合计数。
"""

import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import (
    MockProvider,
    ModelReply,
    OpenAICompatibleProvider,
    StreamDone,
    ToolCall,
)
from app.services.model_providers.ollama_provider import OllamaProvider

MESSAGES = [{"role": "user", "content": "问题"}]


def run(coro):
    return asyncio.run(coro)


def parse_sse(lines) -> list[dict]:
    """把 SSE 响应行解析成 [{type, ...payload}]。

    自己写一份而不是从 test_streaming_api 导入：tests 目录不是包，
    跨测试文件 import 在这里不可行。
    """
    events: list[dict] = []
    name = "message"
    for line in lines:
        line = line.rstrip("\n")
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            payload = json.loads(line[5:].strip())
            events.append({"type": name, **payload})
    return events


def _openai(handler) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(transport=httpx.MockTransport(handler))


def _sse(chunks: list[dict]) -> httpx.Response:
    """构造一个 SSE 响应。

    **必须**带 content-type：provider 靠它区分"SSE 流"与"整包 JSON"，
    没有它就会走整包分支，测试就成了在测另一条路径。
    """
    body = "\n".join(f"data: {json.dumps(chunk)}" for chunk in chunks)
    return httpx.Response(
        200,
        content=f"{body}\n\ndata: [DONE]\n\n".encode(),
        headers={"content-type": "text/event-stream"},
    )


# ---------------------------------------------------------------------------
# OpenAI 兼容 provider
# ---------------------------------------------------------------------------


def test_stream_options_are_requested(monkeypatch):
    """不发 stream_options 就拿不到 usage —— 这是必须发出去的原因。"""
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return _sse([{"choices": [{"delta": {"content": "ok"}}]}])

    run(_openai(handler).generate(model="m", messages=MESSAGES))
    assert captured["stream_options"] == {"include_usage": True}


def test_usage_is_captured_from_the_final_chunk(monkeypatch):
    """usage 在最后一个 chunk，而那个 chunk 的 choices 是空数组。"""
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return _sse(
            [
                {"choices": [{"delta": {"content": "答"}}]},
                # 关键：choices 为空，usage 在这里
                {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 3}},
            ]
        )

    reply = run(_openai(handler).generate(model="m", messages=MESSAGES))
    assert reply.text == "答"
    assert reply.prompt_tokens == 11
    assert reply.completion_tokens == 3


def test_usage_is_none_when_provider_does_not_report(monkeypatch):
    """没上报就是缺数据（None），不能写成 0——0 会被当成"真的没消耗"。"""
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return _sse([{"choices": [{"delta": {"content": "ok"}}]}])

    reply = run(_openai(handler).generate(model="m", messages=MESSAGES))
    assert reply.prompt_tokens is None
    assert reply.completion_tokens is None


def test_whole_body_usage_is_captured(monkeypatch):
    """有些网关忽略 stream=true 直接返回整包 JSON，那条路径也要能拿到 usage。"""
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "答案"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 2},
            },
        )

    reply = run(_openai(handler).generate(model="m", messages=MESSAGES))
    assert reply.prompt_tokens == 7
    assert reply.completion_tokens == 2


def test_provider_rejecting_stream_options_is_retried_without_it(monkeypatch):
    """不认 stream_options 的兼容服务会 400；应当自动退回，而不是整次失败。"""
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if "stream_options" in body:
            return httpx.Response(400, json={"error": "unknown field stream_options"})
        return _sse([{"choices": [{"delta": {"content": "ok"}}]}])

    reply = run(_openai(handler).generate(model="m", messages=MESSAGES))
    assert reply.text == "ok"
    assert len(seen) == 2
    assert "stream_options" in seen[0]
    assert "stream_options" not in seen[1]


def test_other_bad_request_costs_one_extra_attempt(monkeypatch):
    """400 但原因不是 stream_options 时，也会退回重试一次。

    这是有意的取舍：兼容服务拒绝该字段时，错误文案未必点名它
    （有的只回一句 "invalid request"）。窄匹配会让这类服务直接不可用，
    而多一次往返的代价可以忽略——反正第二次也会以同样的错误失败。
    真正要跳过重试可以设 MODEL_STREAM_INCLUDE_USAGE=false。
    """
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, json={"error": "model not found"})

    from app.core.errors import AppError

    with pytest.raises(AppError):
        run(_openai(handler).generate(model="m", messages=MESSAGES))
    # 两次都失败，错误照常抛出
    assert attempts == 2


def test_disabling_stream_usage_avoids_the_extra_attempt(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    monkeypatch.setattr(settings, "model_stream_include_usage", False)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, json={"error": "model not found"})

    from app.core.errors import AppError

    with pytest.raises(AppError):
        run(_openai(handler).generate(model="m", messages=MESSAGES))
    assert attempts == 1


def test_stream_include_usage_can_be_disabled(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    monkeypatch.setattr(settings, "model_stream_include_usage", False)
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return _sse([{"choices": [{"delta": {"content": "ok"}}]}])

    run(_openai(handler).generate(model="m", messages=MESSAGES))
    assert "stream_options" not in captured


# ---------------------------------------------------------------------------
# Ollama provider
# ---------------------------------------------------------------------------


def test_ollama_counts_are_captured(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(request: httpx.Request) -> httpx.Response:
        lines = [
            {"message": {"role": "assistant", "content": "你好"}, "done": False},
            {
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "prompt_eval_count": 21,
                "eval_count": 5,
            },
        ]
        return httpx.Response(
            200, content="\n".join(json.dumps(line) for line in lines).encode()
        )

    reply = run(OllamaProvider(transport=httpx.MockTransport(handler)).generate(
        model="qwen", messages=MESSAGES
    ))
    assert reply.prompt_tokens == 21
    assert reply.completion_tokens == 5


def test_ollama_without_counts_is_none(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(request: httpx.Request) -> httpx.Response:
        lines = [{"message": {"role": "assistant", "content": "你好"}, "done": True}]
        return httpx.Response(200, content=json.dumps(lines[0]).encode())

    reply = run(OllamaProvider(transport=httpx.MockTransport(handler)).generate(
        model="qwen", messages=MESSAGES
    ))
    assert reply.prompt_tokens is None
    assert reply.completion_tokens is None


# ---------------------------------------------------------------------------
# Mock provider
# ---------------------------------------------------------------------------


def test_mock_does_not_fake_usage():
    """Mock 背后没有真实模型调用，不能编一个 token 数出来。"""
    reply = run(MockProvider().generate(model="m", messages=MESSAGES))
    assert reply.prompt_tokens is None
    assert reply.completion_tokens is None


# ---------------------------------------------------------------------------
# 运行时：工具循环里多次模型调用的 token 要累加
# ---------------------------------------------------------------------------


class _ScriptedProvider:
    """按脚本依次返回回复，并记录每次调用。"""

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = 0

    async def generate(self, *, model, messages, tools=None):
        self.calls += 1
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def test_tokens_accumulate_across_tool_loop_iterations(client, conversation, allow_echo, monkeypatch):
    """工具循环里模型会被调用多次，每次都是一次真实计量，要累加而不是只取最后一次。"""
    provider = _ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(ToolCall(id="c1", name="echo", arguments={"text": "hi"}),),
                prompt_tokens=100,
                completion_tokens=10,
            ),
            ModelReply(text="最终答案", prompt_tokens=200, completion_tokens=20),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "跑一次工具"},
    )
    assert response.status_code == 200
    assert provider.calls == 2

    run_id = response.json()["run_id"]
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["prompt_tokens"] == 300
    assert run["completion_tokens"] == 30


def test_run_without_reported_usage_stays_null(client, conversation, monkeypatch):
    """没上报就留 null——写成 0 会被报表当成"真的没消耗"。"""
    provider = _ScriptedProvider([ModelReply(text="答案")])
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )
    run_id = response.json()["run_id"]
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["prompt_tokens"] is None
    assert run["completion_tokens"] is None


def test_usage_report_shows_coverage(client, conversation, allow_echo, monkeypatch):
    """报表要给出 token 合计的覆盖范围，不能只给一个合计数。"""
    provider = _ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(ToolCall(id="c1", name="echo", arguments={"text": "hi"}),),
                prompt_tokens=100,
                completion_tokens=10,
            ),
            ModelReply(text="最终答案", prompt_tokens=200, completion_tokens=20),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "跑一次工具"},
    )

    overview = client.get("/api/v1/usage/overview", params={"days": 30}).json()
    assert overview["prompt_tokens"] == 300
    assert overview["completion_tokens"] == 30
    assert overview["runs_with_usage"] == 1
    assert overview["usage_coverage"] == 1.0


def test_usage_report_marks_unreported_runs(client, conversation, monkeypatch):
    """一次上报 + 一次没上报：覆盖范围必须小于 1，让用户知道合计是下界。"""
    provider = _ScriptedProvider(
        [
            ModelReply(text="有计量", prompt_tokens=10, completion_tokens=2),
            ModelReply(text="没计量"),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    for _ in range(2):
        client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            json={"content": "你好"},
        )

    overview = client.get("/api/v1/usage/overview", params={"days": 30}).json()
    assert overview["runs"] == 2
    assert overview["runs_with_usage"] == 1
    assert overview["usage_coverage"] == 0.5
    assert overview["prompt_tokens"] == 10


def test_streaming_path_accumulates_tokens_the_same_way(client, conversation, allow_echo, monkeypatch):
    """流式与非流式是两套循环实现，口径必须一致：多次调用也要累加。

    这条用例是补上一个真实的漏改——流式路径当时漏传 usage，
    整个流以 `error` 帧结束，而非流式的测试全绿。
    """
    provider = _ScriptedProvider(
        [
            ModelReply(
                text="",
                tool_calls=(ToolCall(id="c1", name="echo", arguments={"text": "hi"}),),
                prompt_tokens=100,
                completion_tokens=10,
            ),
            ModelReply(text="最终答案", prompt_tokens=200, completion_tokens=20),
        ]
    )
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": "跑一次工具"},
    ) as response:
        assert response.status_code == 200
        lines = list(response.iter_lines())

    events = parse_sse(lines)
    assert events[-1]["type"] == "completed", events[-1]
    run_id = events[0]["run_id"]

    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["prompt_tokens"] == 300
    assert run["completion_tokens"] == 30
