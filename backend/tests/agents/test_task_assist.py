import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.agents.runtime.task_assist import (
    assess_criteria,
    compact_history,
    criteria_count,
    retry_stream,
    steps,
)


def test_criteria_only_count_numbered_verdicts_with_evidence():
    total = criteria_count("task\n\n验收标准（逐项验证并提供依据）\n- a\n- b\n- c")
    assert assess_criteria("验收1：通过，检查成功\n验收2：待确认，权限不足\n验收3：通过", total) == {
        "total": 3,
        "reported": 2,
        "passed": 1,
    }


def test_preserve_constraints():
    assert steps("查询价格，然后对比；生成报告") == ["查询价格", "对比", "生成报告"]
    messages = [{"role": "user", "content": "a" * 1300 + "\n禁止覆盖\n" + "b" * 500} for _ in range(4)]
    result, saved = compact_history(messages)
    assert saved > 0 and "禁止覆盖" in result[0]["content"]
    assert result[-2:] == messages[-2:]
    assert len(messages[0]["content"]) > 1800


def test_turn_deadline_honors_configured_budget(monkeypatch):
    monkeypatch.setattr(settings, "model_request_deadline_seconds", 0.02)

    async def slow():
        await asyncio.sleep(1)
        yield "late"

    async def consume():
        with pytest.raises(AppError) as exc:
            async for _ in retry_stream(slow, SimpleNamespace(event=lambda *a, **k: None), 1):
                pass
        assert exc.value.details["turn_budget_exhausted"]

    asyncio.run(consume())


def test_retry_before_first_event_only():
    async def check():
        attempts = []

        async def provider():
            attempts.append(True)
            if len(attempts) == 1:
                raise TimeoutError
            yield "partial"
            raise ConnectionError

        stream = retry_stream(provider, SimpleNamespace(event=lambda *a, **k: None), 1)
        assert await anext(stream) == "partial"
        with pytest.raises(ConnectionError):
            await anext(stream)
        assert len(attempts) == 2

    asyncio.run(check())
