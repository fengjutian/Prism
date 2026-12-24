"""Only canonical diagnostics may cross the provider trust boundary."""

import json
import time
from dataclasses import dataclass
from typing import Any

from app.core.errors import AppError, ErrorCode


@dataclass(frozen=True)
class RetryWait:
    kind: str
    until_ms: int

    @classmethod
    def after(cls, kind: str, delay: float) -> "RetryWait":
        return cls(kind, round((time.time() + delay) * 1000))


_CODES = {
    "insufficient_quota",
    "quota_exceeded",
    "billing_hard_limit_reached",
    "insufficient_balance",
    "rate_limit_error",
    "rate_limit_exceeded",
    "too_many_requests",
    "overloaded_error",
    "server_error",
    "authentication_error",
    "invalid_request_error",
    "invalid_api_key",
    "context_length_exceeded",
    "model_not_found",
    "permission_error",
    "insufficient_credits",
    "1002",
    "1008",
    "1302",
    "1305",
}


def check_response_error(payload: object) -> None:
    if not isinstance(payload, dict):
        return
    base = payload.get("base_resp")
    if payload.get("error") or (isinstance(base, dict) and base.get("status_code") not in (None, 0, "0")):
        raise provider_error(payload, "模型服务返回错误事件", {})


def provider_error(source: object, fallback: str, details: dict[str, Any]) -> AppError:
    # Never store free-form text, arbitrary codes, headers or echoed request data.
    if isinstance(source, bytes):
        # 用独立变量承接解析结果：解析失败时 source 仍然是原始 bytes，
        # 下面才能安全地截断解码（直接回写 source 会把「原始字节」丢掉）。
        decoded: object
        try:
            decoded = json.loads(source[:16384])
        except (ValueError, RecursionError):
            decoded = source[:4096].decode("utf-8", "replace")
        source = decoded
    if isinstance(source, dict):
        source = source.get("error") or source.get("base_resp") or source
    fields = source if isinstance(source, dict) else {"message": source}
    codes = [str(fields.get(key, "")).lower() for key in ("code", "type", "status_code")]
    code = next((item for item in codes if item in _CODES), "")
    if code:
        details["provider_error_type"] = code
    text = " ".join([*codes, str(fields.get("message", "")), str(fields.get("status_msg", ""))]).lower()
    status = details.get("provider_status")
    reason = ""
    quota_code = code == "quota_exceeded" and not any(
        marker in text for marker in ("per minute", "per second", "rpm", "tpm", "rate limit")
    )
    if (
        quota_code
        or status == 402
        or any(
            marker in text
            for marker in (
                "insufficient_quota",
                "insufficient_balance",
                "insufficient_credits",
                "billing_hard_limit",
                "insufficient balance",
                "insufficient credit",
                "credit balance is too low",
                "quota exhausted",
                "quota exceeded for billing",
                "exceeded your quota",
                "insufficient funds",
                "exceeded your current quota",
                "out of credits",
                "余额不足",
                "额度耗尽",
                "额度不足",
                "余额已用尽",
                "配额不足",
                "额度已用完",
                "配额已用尽",
            )
        )
        or (code == "1008" and "status_code" in fields)
    ):
        kind, reason = "quota", "模型额度不足，请切换模型或检查供应商账户余额和套餐"
    elif any(
        marker in text for marker in ("overloaded", "server busy", "服务繁忙", "系统繁忙", "capacity exceeded")
    ):
        kind, reason = "busy", "模型服务繁忙，请稍后重试"
    elif (
        status == 429
        or (code == "1002" and "status_code" in fields)
        or any(
            marker in text
            for marker in (
                "rate_limit",
                "rate limit",
                "too many requests",
                "请求频率",
                "限流",
                "并发限制",
            )
        )
    ):
        kind, reason = "rate_limit", "模型请求受限，请稍后重试"
        for marker, label in (
            ("tokens per min", "TPM"),
            ("requests per min", "RPM"),
            ("tpm", "TPM"),
            ("rpm", "RPM"),
            ("concurrency", "并发"),
            ("并发", "并发"),
        ):
            if marker in text:
                reason = f"模型请求超过{label}限制，请稍后重试"
                break
    elif status in (503, 529):
        kind, reason = "busy", "模型服务繁忙或暂不可用，请稍后重试"
    if reason:
        details.update(provider_kind=kind, provider_error=reason)
        fallback = f"{reason}（{fallback}）"
    if code:
        fallback += f" [{code}]"
    return AppError(ErrorCode.MODEL_PROVIDER_ERROR, fallback, status_code=502, details=details)
