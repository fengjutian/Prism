"""Capability flags and request mapping adapted from Octop 3935f843.

Copyright (c) 2026 Octop. See docs/features/model-reasoning.md for the MIT license.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ModelCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    vision: bool = False
    embedding: bool = False
    rerank: bool = False
    adapter: Literal["openai_reasoning_effort", "thinking", "openrouter"] | None = None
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
        return fields
