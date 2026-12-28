"""Per-scenario fault schedules. Never install hooks in production services."""

import asyncio
from collections import Counter
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.errors import AppError, ErrorCode


class Fault(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    target: Literal["model", "tool", "network", "database", "worker"]
    attempt: int = Field(ge=1, le=1000000, strict=True)
    kind: Literal[
        "first_response_timeout",
        "429",
        "500",
        "502",
        "503",
        "400",
        "401",
        "timeout",
        "disconnect",
        "unavailable",
        "cancel",
    ]

    @model_validator(mode="after")
    def validate_target(self) -> Self:
        allowed = {
            "tool": {"timeout", "disconnect"},
            "network": {"timeout", "disconnect"},
            "database": {"unavailable"},
            "worker": {"cancel"},
            "model": {"first_response_timeout", "429", "500", "502", "503", "400", "401", "timeout"},
        }
        if self.kind not in allowed[self.target]:
            raise ValueError("Unsupported fault for target")
        return self


class FaultPlan:
    def __init__(self, rules: list[Fault]) -> None:
        self.pending: dict[tuple[str, int], Fault] = {(rule.target, rule.attempt): rule for rule in rules}
        if len(self.pending) != len(rules):
            raise ValueError("Duplicate fault at the same target and attempt")
        self.attempts: Counter[str] = Counter()

    def hit(self, target: str) -> None:
        self.attempts[target] += 1
        rule = self.pending.pop((target, self.attempts[target]), None)
        if rule is None:
            return
        if target == "model":
            if rule.kind in {"first_response_timeout", "timeout"}:
                detail = (
                    "等待模型首次响应超时"
                    if rule.kind == "first_response_timeout"
                    else "模型服务响应超时，请稍后重试"
                )
                raise AppError(
                    ErrorCode.MODEL_TIMEOUT,
                    detail,
                    status_code=504,
                    details={"first_response_timeout": rule.kind == "first_response_timeout"},
                )
            raise AppError(
                ErrorCode.MODEL_PROVIDER_ERROR,
                "模型服务不可用，请稍后重试",
                status_code=502,
                details={"provider_status": int(rule.kind), "retry_after": 0},
            )
        if rule.kind == "cancel":
            raise asyncio.CancelledError
        if rule.kind == "timeout":
            raise TimeoutError(target)
        raise ConnectionError(target)

    def verify(self) -> None:
        if self.pending:
            raise AssertionError(f"Untriggered faults: {sorted(self.pending)}")
