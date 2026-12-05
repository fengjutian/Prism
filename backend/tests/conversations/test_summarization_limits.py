"""摘要输入上限与上下文溢出降级（docs/features/conversations/summarization-limits.md）。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import Conversation, Message
from app.services.agents import agent_runtime as agent_runtime_module
from app.services.conversations.context import ChatMessage
from app.services.conversations.summarizer import (
    PLACEHOLDER_SUMMARY,
    fit_history,
    is_context_overflow,
    summarize_with_limits,
)
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    StreamDone,
    _looks_like_context_overflow,
)

SUMMARY_MARK = "对话摘要器"


def _overflow() -> AppError:
    return AppError(
        ErrorCode.MODEL_PROVIDER_ERROR,
        "模型服务返回错误状态 400",
        status_code=502,
        details={"provider_status": 400, "context_overflow": True},
    )


class FlakySummaryProvider(ModelProvider):
    """摘要调用按脚本失败；正常回答永远成功。"""

    def __init__(self, *, overflow_times: int = 0, other_error: bool = False) -> None:
        self.calls: list[list[dict]] = []
        self.overflow_times = overflow_times
        self.other_error = other_error

    @staticmethod
    def _is_summary(messages: list[dict]) -> bool:
        return any(SUMMARY_MARK in str(message.get("content") or "") for message in messages)

    async def generate(self, *, model, messages, tools=None):
        self.calls.append(list(messages))
        if self._is_summary(messages):
            if self.other_error:
                raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "429", status_code=502)
            if self.overflow_times > 0:
                self.overflow_times -= 1
                raise _overflow()
            return ModelReply(text="摘要：聊了很久，结论是 X。")
        return ModelReply(text="这是正常回答")

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))

    @property
    def summary_calls(self) -> int:
        return sum(1 for call in self.calls if self._is_summary(call))


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def _messages(count: int, *, size: int = 4000) -> list[ChatMessage]:
    return [ChatMessage(role="user", content=f"{index} " + "字" * size) for index in range(count)]


def test_fit_history_drops_the_oldest_first():
    kept = fit_history(_messages(5), 3000)
    assert 1 < len(kept) < 5
    # 保留的是**最新**的几条
    assert kept[-1].content.startswith("4 ")


def test_fit_history_keeps_at_least_one_message():
    kept = fit_history(_messages(3), 1)
    assert len(kept) == 1
    assert kept[0].content.startswith("2 ")


def test_fit_history_is_a_noop_when_under_the_limit():
    messages = _messages(2, size=10)
    assert fit_history(messages, 10_000) == messages


def test_context_overflow_detection():
    assert is_context_overflow(_overflow())
    assert not is_context_overflow(AppError(ErrorCode.MODEL_PROVIDER_ERROR, "429", status_code=502))
    assert not is_context_overflow(RuntimeError("boom"))


def test_gateway_classifies_provider_error_bodies():
    assert _looks_like_context_overflow(b'{"error":{"code":"context_length_exceeded"}}')
    assert _looks_like_context_overflow(b"This model's maximum context length is 8192 tokens")
    assert not _looks_like_context_overflow(b'{"error":{"code":"rate_limit_exceeded"}}')


# ---------------------------------------------------------------------------
# 降级阶梯
# ---------------------------------------------------------------------------


def _run(coro):
    return asyncio.run(coro)


def test_summarize_with_limits_normal_path():
    provider = FlakySummaryProvider()
    outcome = _run(
        summarize_with_limits(
            provider,
            model="mock",
            messages=_messages(4, size=10),
            previous_summary=None,
            max_chars=2000,
            primary_tokens=8000,
            retry_tokens=4000,
        )
    )
    assert outcome.degraded is None
    assert outcome.text.startswith("摘要")
    assert provider.summary_calls == 1


def test_overflow_retries_with_a_smaller_input_then_succeeds():
    provider = FlakySummaryProvider(overflow_times=1)
    outcome = _run(
        summarize_with_limits(
            provider,
            model="mock",
            messages=_messages(6),
            previous_summary=None,
            max_chars=2000,
            primary_tokens=1_000_000,
            retry_tokens=50,
        )
    )
    assert outcome.degraded == "retry"
    assert provider.summary_calls == 2
    # 第二次请求确实更短
    first, second = provider.calls[0], provider.calls[1]
    assert sum(len(str(m.get("content") or "")) for m in second) < sum(
        len(str(m.get("content") or "")) for m in first
    )


def test_overflow_twice_writes_a_placeholder():
    provider = FlakySummaryProvider(overflow_times=99)
    outcome = _run(
        summarize_with_limits(
            provider,
            model="mock",
            messages=_messages(6),
            previous_summary=None,
            max_chars=2000,
            primary_tokens=1_000_000,
            retry_tokens=50,
        )
    )
    assert outcome.degraded == "placeholder"
    assert outcome.text == PLACEHOLDER_SUMMARY
    assert provider.summary_calls == 2


def test_overflow_at_the_minimum_skips_the_retry():
    """两档裁到同一批消息时不该再发一次注定失败的请求。"""
    provider = FlakySummaryProvider(overflow_times=99)
    outcome = _run(
        summarize_with_limits(
            provider,
            model="mock",
            messages=_messages(2),
            previous_summary=None,
            max_chars=2000,
            primary_tokens=1,
            retry_tokens=1,
        )
    )
    assert outcome.degraded == "placeholder"
    assert provider.summary_calls == 1


def test_other_errors_are_not_swallowed():
    provider = FlakySummaryProvider(other_error=True)
    with pytest.raises(AppError) as caught:
        _run(
            summarize_with_limits(
                provider,
                model="mock",
                messages=_messages(3, size=10),
                previous_summary=None,
                max_chars=2000,
                primary_tokens=8000,
                retry_tokens=4000,
            )
        )
    assert caught.value.details is None


# ---------------------------------------------------------------------------
# 运行时：占位摘要要推进覆盖范围
# ---------------------------------------------------------------------------


def _use(monkeypatch, provider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _seed_history(conversation_id: str, *, rounds: int = 10, size: int = 3000) -> None:
    now = datetime.now(UTC)
    with SessionLocal() as db:
        for index in range(rounds):
            for role in ("user", "assistant"):
                db.add(
                    Message(
                        conversation_id=conversation_id,
                        role=role,
                        content=f"{role}-{index} " + "内容" * (size // 2),
                        created_at=now + timedelta(seconds=index * 2 + (role == "assistant")),
                    )
                )
        db.commit()


def test_placeholder_summary_advances_coverage(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "context_summary_limits_enabled", True)
    monkeypatch.setattr(settings, "context_summary_input_token_limit", 1_000_000)
    monkeypatch.setattr(settings, "context_summary_input_retry_token_limit", 50)
    monkeypatch.setattr(settings, "context_summary_placeholder_keep_messages", 4)

    _seed_history(conversation["id"])
    provider = FlakySummaryProvider(overflow_times=99)
    _use(monkeypatch, provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "继续"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["content"] == "这是正常回答"

    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        assert row.summary == PLACEHOLDER_SUMMARY
        # 覆盖范围必须前进：否则下一轮会拿同一段历史再失败一次
        assert row.summary_message_count > 0

    # 主调用 + 重试，一共两次；没有第三次
    assert provider.summary_calls == 2
