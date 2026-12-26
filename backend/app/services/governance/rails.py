"""声明式 Rail 协议与 pipeline 合并规则。

借鉴 NeMo Guardrails 的 rail 分层：检查点固定、策略声明式、结果按
deny-overrides 合并。这里只放与运行时无关的声明与合并逻辑；具体 rail
实现（正则 / 语义 / 模型）在 ``guardrails.py``，避免两个模块互相 import。

项目现有的 ``SURFACES`` 比 NeMo 的五类 rail 更细（工具结果、知识、附件、
记忆、摘要、记忆写入），这里保留它们，只用 ``stage`` 表达检查阶段。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

# 现有 direction/surface 到检查阶段的映射。stage 是声明式的，不改动既有检查点。
STAGES: dict[str, str] = {
    "input": "input",
    "output": "output",
    "tool_result": "execution",
    "tool_args": "execution",
    "knowledge": "retrieval",
    "attachment": "input",
    "memory": "retrieval",
    "summary": "retrieval",
    "mem_write": "memory",
}

ACTIONS = ("pass", "log", "redact", "block")
_ACTION_RANK = {name: rank for rank, name in enumerate(ACTIONS)}

FAILURE_POLICIES = ("", "fail_open", "fail_closed")


def merge_action(actions: Sequence[str]) -> str:
    """deny-overrides：block > redact > log > pass。"""
    best = "pass"
    for action in actions:
        if _ACTION_RANK.get(action, 0) > _ACTION_RANK[best]:
            best = action
    return best


@dataclass(frozen=True)
class GuardrailHit:
    policy_id: str | None
    policy_name: str
    direction: str
    action: str
    rule: str


@dataclass
class RailContext:
    """一次 rail 检查的输入；``state`` 用于同一次 pipeline 内共享中间结果。"""

    db: Any
    text: str
    original_text: str
    direction: str
    stage: str
    sensitivity_level: str
    simulate: bool = False
    run_id: str | None = None
    # 证据校验 rail 使用：question 是用户问题，evidence 是 label -> 证据文本。
    question: str = ""
    evidence: dict[str, str] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RailSpec:
    """一条 rail 的声明式属性；创建 rail 时固定，不在运行时改。"""

    name: str
    kind: str  # builtin | semantic | regex | model
    stage: str
    surfaces: frozenset[str]
    action: str = "block"
    timeout_seconds: float | None = None
    failure_policy: str = ""  # "" 表示回落到全局 guardrail_fail_open
    priority: int = 100
    policy_id: str | None = None
    short_circuit: bool = False


@dataclass
class RailVerdict:
    action: str = "pass"
    text: str | None = None  # None 表示不改写文本
    hits: list[GuardrailHit] = field(default_factory=list)


class Rail(Protocol):
    spec: RailSpec

    def run(self, ctx: RailContext) -> RailVerdict: ...


class AsyncRail(Protocol):
    spec: RailSpec

    async def arun(self, ctx: RailContext) -> RailVerdict: ...
