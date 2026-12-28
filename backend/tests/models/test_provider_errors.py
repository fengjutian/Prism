import asyncio
from unittest.mock import Mock

import pytest

from app.core.errors import AppError
from app.services.agents.runtime.task_assist import retry_stream
from app.services.model_providers.provider_errors import check_response_error, provider_error


@pytest.mark.parametrize(
    ("status", "message", "kind", "label"),
    [
        (429, "tokens per minute", "rate_limit", "TPM"),
        (429, "requests per minute", "rate_limit", "RPM"),
        (429, "overloaded", "busy", "繁忙"),
        (503, "", "busy", "繁忙"),
        (429, "insufficient balance", "quota", "切换模型"),
        (429, "quota exceeded per minute", "rate_limit", "请求受限"),
    ],
)
def test_safe_reason(status, message, kind, label):
    payload = {"error": {"message": message + " private@email.test", "code": "sk-sensitive"}}
    exc = provider_error(payload, "error", {"provider_status": status})
    assert exc.details["provider_kind"] == kind
    assert label in exc.message
    for secret in ("private@email.test", "sk-sensitive"):
        assert secret not in str(exc.details) + exc.message


def test_inline_quota_failure_skips_agent_retry():
    attempts = []

    async def source():
        attempts.append(True)
        check_response_error({"base_resp": {"status_code": 1008, "status_msg": "余额不足"}})
        yield None

    async def consume():
        return [item async for item in retry_stream(source, Mock(), 1, notify_retry=True)]

    with pytest.raises(AppError, match="切换模型"):
        asyncio.run(consume())
    assert len(attempts) == 1
