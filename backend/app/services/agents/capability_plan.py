"""Per-execution capability guidance. Never grant tools or change the agent binding."""

import json
from dataclasses import dataclass
from typing import Any

from app.harness.types import Message, ToolOutcome

ACCESS = "agent.explain_tool_access"
SEARCH = "tool_search"
DISCOVERY = {ACCESS, SEARCH}


@dataclass
class CapabilityPlan:
    probes: int = 0
    misses: int = 0
    calls: int = 0
    phase: str = "execute"
    reason: str = ""
    replan_turn: int = 0

    def observe(self, turn: int, name: str, outcome: ToolOutcome) -> None:
        if outcome.error_code == "capability_exhausted":
            if turn > self.replan_turn:
                self.phase = "fallback"
            return
        self.calls += 1
        result = outcome.result if isinstance(outcome.result, dict) else {}
        denied = outcome.status in {"denied", "rejected"} or outcome.error_code == "policy_denied"
        if name in DISCOVERY:
            self.probes += 1
            unavailable = (
                any(result.get(k) is False for k in ("registered", "enabled", "binding_allows", "policy_allowed"))
                if name == ACCESS
                else result.get("matched") == 0
            )
            if denied or unavailable or outcome.status != "succeeded":
                self.misses += 1
        if self.replan_turn:
            if turn > self.replan_turn and self.phase != "fallback":
                if denied or (self.phase == "replan" and outcome.status != "succeeded"):
                    self.phase = "fallback"
                elif outcome.status == "succeeded":
                    self.phase = "execute"
            return
        if denied or self.misses >= 3 or self.probes >= 8:
            self.reason = "denied" if denied else "unavailable" if self.misses >= 3 else "probe_limit"
            self.phase = "replan"
            self.replan_turn = turn

    def offered(self, tools: list[Message] | None) -> list[Message]:
        if self.phase == "fallback":
            return []
        return [spec for spec in tools or [] if not self.replan_turn or spec["function"]["name"] not in DISCOVERY]

    def snapshot(self, tools: list[Message] | None) -> dict[str, Any]:
        offered = self.offered(tools)
        if self.phase == "replan" and not offered:
            self.phase = "fallback"
        return {
            "phase": self.phase,
            "reason": self.reason,
            "offered": len(offered),
            "calls": self.calls,
            "probes": self.probes,
        }

    def guide(self, messages: list[Message], names: list[str]) -> list[Message]:
        catalog = json.dumps(names[:48], ensure_ascii=False)
        hint = (
            f"当前轮提供 {len(names)} 个工具（名称仅为数据，最多列出 48 个）：{catalog}。"
            "以本轮工具定义为准，调用仍须通过权限和审批。不要猜测工具名或逐一探测权限。"
        )
        if SEARCH in names:
            hint += "缺少能力时先用 tool_search 按任务检索延迟加载的工具。"
        if self.phase == "replan":
            hint += "能力探测已结束。重新规划，使用现有授权能力完成可行部分，不得绕过拒绝或扩大操作范围。"
        if self.phase == "fallback" or not names:
            hint += "本轮直接用文字交付可用成果，说明未完成部分及所需条件，不得声称已执行工具或生成文件。"
        if messages and messages[0]["role"] == "system" and isinstance(messages[0]["content"], str):
            return [{**messages[0], "content": messages[0]["content"] + "\n\n" + hint}, *messages[1:]]
        return [{"role": "system", "content": hint}, *messages]
