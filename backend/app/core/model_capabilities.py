"""Capability flags and request mapping adapted from Octop 3935f843.

Copyright (c) 2026 Octop. See docs/features/models/model-reasoning.md for the MIT license.
"""

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# 能力配置的 schema 版本。
#
# **为什么需要版本号**：能力模型是 `extra="forbid"`，写进去一个不认识的字段，
# 整条记录就读不出来。目录库里存的能力可能来自更新版本的后端，
# 没有版本号就分不清「字段写错了」与「字段是新的」。
# 带版本号的记录按版本处理：版本比当前新 → 读不懂就不猜（宁可回落，也别瞎解释）。
CAPABILITIES_SCHEMA_VERSION = 1

# 能力块里的**元字段**：它们不是能力本身，读的时候必须先剥掉
# （`extra="forbid"` 会把它们当成未知字段拒掉）。
METADATA_FIELDS = frozenset({"version", "schema_version"})

# 推理适配器。新增的都是 opt-in：默认 `adapter=None`，不配置就一个字段都不发。
Adapter = Literal[
    # 已有的三种（行为逐字节不变，见 docs/features/models/model-reasoning.md）
    "openai_reasoning_effort",
    "thinking",
    "openrouter",
    # 新增的四种
    "anthropic_budget",  # Anthropic 扩展思考：budget_tokens（整数）
    "dashscope",  # 通义千问：enable_thinking + thinking_budget
    "status_only",  # 只在响应里报思考状态，请求侧没有字段
    "thinking_nested_effort",  # thinking 里再套一层 effort
]


class ModelCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    vision: bool = False
    embedding: bool = False
    rerank: bool = False
    # 该模型的输入上下文上限（token）。None = 未知，不做候选过滤；
    # 它只决定「能不能把这次输入交给这个候选」，不参与计费。
    max_input_tokens: int | None = Field(default=None, ge=1)
    ppt_schema: Literal["auto", "compact", "full"] = "auto"
    adapter: Adapter | None = None
    mode: Literal["auto", "enabled", "disabled"] = "auto"
    effort: str | None = Field(default=None, min_length=1)

    @property
    def chat_eligible(self) -> bool:
        return not (self.embedding or self.rerank)

    def reasoning_fields(self) -> dict[str, object]:
        effort = self.effort if self.mode != "disabled" else None
        if self.adapter == "openai_reasoning_effort":
            if self.mode == "disabled":
                return {"reasoning_effort": "none"}
            return {"reasoning_effort": effort} if effort else {}

        fields: dict[str, object] = {}
        if self.adapter == "thinking":
            if self.mode != "auto":
                fields["thinking"] = {"type": self.mode}
            if effort:
                fields["reasoning_effort"] = effort
        elif self.adapter == "openrouter":
            reasoning: dict[str, object] = {}
            if self.mode != "auto":
                reasoning["enabled"] = self.mode == "enabled"
            if effort:
                reasoning["effort"] = effort
            if reasoning:
                fields["reasoning"] = reasoning
        elif self.adapter == "anthropic_budget":
            # Anthropic 的扩展思考用**整数**预算：budget_tokens 必须小于 max_tokens。
            # 读不出整数预算就不发这个字段——发半截的 thinking 会被上游拒。
            budget = _budget_from_effort(effort)
            if self.mode != "disabled" and budget:
                fields["thinking"] = {"type": "enabled", "budget_tokens": budget}
        elif self.adapter == "dashscope":
            # 通义千问：enable_thinking 开关 + thinking_budget 预算。
            budget = _budget_from_effort(effort)
            if self.mode == "disabled":
                fields["enable_thinking"] = False
            else:
                if self.mode == "enabled" or budget:
                    fields["enable_thinking"] = True
                if budget:
                    fields["thinking_budget"] = budget
        elif self.adapter == "thinking_nested_effort":
            thinking: dict[str, object] = {}
            if self.mode != "auto":
                thinking["type"] = self.mode
            if effort:
                thinking["effort"] = effort
            if thinking:
                fields["thinking"] = thinking
        # status_only：请求侧没有字段（上游自己在响应里报思考状态），什么都不加。
        return fields


def _budget_from_effort(effort: str | None) -> int | None:
    """把 effort 字符串读成整数预算。

    只认十进制正整数：`"8192"` → 8192；`"high"` / `""` / `"0"` → None
    （读不出来就不发预算字段，而不是猜一个）。
    """
    if not effort:
        return None
    try:
        value = int(effort.strip())
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _strip_metadata(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if key not in METADATA_FIELDS}


def schema_version_of(payload: Mapping[str, Any]) -> int | None:
    """读能力块里的版本号；没有就返回 None（按当前版本处理）。"""
    for key in ("version", "schema_version"):
        value = payload.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def parse_capabilities(payload: Any, *, strict: bool = True) -> ModelCapabilities | None:
    """读一份能力配置。

    **两种行为都要有测试钉住**（能力模型是 `extra="forbid"`，遇到未知字段
    整条记录就读不出来——这是有意的，但读路径需要容错）：

    - `strict=True`：**照实读**。未知字段、非法类型一律报错
      （`ValidationError`），调用方据此拒绝这份配置。
    - `strict=False`：**容错读**。未知字段被丢掉，已知字段照常读出来；
      实在读不懂（不是对象 / 版本比当前新）返回 None，让调用方回落。

    `version` / `schema_version` 是元字段，两种模式都会先剥掉。
    """
    if payload is None:
        return None
    if not isinstance(payload, Mapping):
        if strict:
            raise ValueError("能力配置必须是对象")
        return None

    version = schema_version_of(payload)
    if version is not None and version > CAPABILITIES_SCHEMA_VERSION:
        if strict:
            raise ValueError(f"能力配置版本过新：{version} > {CAPABILITIES_SCHEMA_VERSION}")
        return None

    fields = _strip_metadata(payload)
    if strict:
        # extra="forbid"：未知字段在这里抛 ValidationError。
        return ModelCapabilities.model_validate(fields)

    known = set(ModelCapabilities.model_fields)
    trimmed = {key: value for key, value in fields.items() if key in known}
    try:
        return ModelCapabilities.model_validate(trimmed)
    except Exception:
        return None
