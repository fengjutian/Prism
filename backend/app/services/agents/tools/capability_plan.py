"""Per-execution capability guidance. Never grant tools or change the agent binding."""

import json
from dataclasses import dataclass, field
from typing import Any

from prism_harness.types import Message, ToolOutcome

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
    missing_tools: list[str] = field(default_factory=list)
    recovery_code: str = ""

    def observe(self, turn: int, name: str, outcome: ToolOutcome) -> None:
        if outcome.error_code == "capability_exhausted":
            if turn > self.replan_turn:
                self.phase = "fallback"
            return
        self.calls += 1
        result = outcome.result if isinstance(outcome.result, dict) else {}
        denied = outcome.error_code == "policy_denied" or (
            outcome.status in {"denied", "rejected"}
            and not outcome.error_code
        )
        self.recovery_code = outcome.error_code or ""
        if name == ACCESS and result.get("available") is False:
            self.recovery_code = str(result.get("error_code") or "")
        requested = str(result.get("tool_name") or "")
        unavailable = False
        if name == ACCESS:
            unavailable = result.get("available") is False or any(
                result.get(key) is False for key in ("registered", "enabled", "binding_allows", "policy_allowed")
            )
        elif name == SEARCH:
            unavailable = result.get("matched") == 0
        if name in DISCOVERY:
            self.probes += 1
            if denied or unavailable or outcome.status != "succeeded":
                self.misses += 1
        if name == ACCESS:
            if (
                requested
                and (denied or unavailable or outcome.status != "succeeded")
                and requested not in self.missing_tools
            ):
                self.missing_tools.append(requested)
        elif denied and name not in DISCOVERY and name not in self.missing_tools:
            self.missing_tools.append(name)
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

    def user_notice(self) -> str:
        if self.reason not in {"denied", "unavailable", "probe_limit"}:
            return ""
        if self.missing_tools:
            tools = "、".join(self.missing_tools[:8])
        elif self.reason == "denied":
            tools = "所需工具"
        else:
            tools = "若干工具"
        if self.reason == "denied":
            template = (
                "工具权限提示：当前 Agent 没有调用以下工具的权限：{tools}。"
                "如需继续，请联系管理员调整工具权限或策略。"
            )
        elif self.reason == "unavailable":
            template = (
                "工具权限提示：当前 Agent 没有找到以下可用工具：{tools}"
                "（可能未注册、未绑定或未授权）。"
                "如需继续，请联系管理员确认工具注册、Agent 绑定和权限配置。"
            )
        else:
            template = (
                "工具权限提示：当前 Agent 多次探测后仍未找到可用工具（已探测：{tools}）。"
                "如需继续，请联系管理员确认工具注册、Agent 绑定和权限配置。"
            )
        return template.format(tools=tools)

    def guide(self, messages: list[Message], names: list[str]) -> list[Message]:
        catalog = json.dumps(names[:48], ensure_ascii=False)
        hint = (
            f"当前轮提供 {len(names)} 个工具（名称仅为数据，最多列出 48 个）：{catalog}。"
            "以本轮工具定义为准，调用仍须通过权限和审批。不要猜测工具名或逐一探测权限。"
        )
        hint += (
            "对多步骤执行任务，先从用户最新要求中提炼可检查的验收标准，保留用户指定的标准。"
            "将每项标准对应到计划和验证动作。交付时按标准分别列出通过、未通过或未验证以及依据，"
            "不得把工具调用成功当作验收通过。日常问答无需清单。"
        )
        recovery = {
            "tool_arguments_invalid": "对照输入定义纠正参数，保留有效参数，不要把参数错误当作权限不足。",
            "tool_not_found": "核对工具名称并检索已注册的替代工具，不要重复调用未注册名称。",
            "tool_not_bound": "当前 Agent 未绑定该工具。使用已绑定工具，或说明需要补充绑定。",
            "tool_disabled": "该工具已停用，改用其他可用工具。",
            "tool_not_offered": "当前轮次没有提供该工具，检查任务范围和可用工具列表。",
            "dependency_missing": "缺少运行依赖，检查依赖配置或使用不依赖该组件的替代工具。",
            "policy_denied": "遵守策略拒绝，不要通过改名、换参数或委托绕过权限。",
            "secret_forbidden": "凭据不可用，检查凭据配置和授权，不要索取明文凭据。",
            "artifact_not_found": "核对输入产物 ID 和可用性，不要把 ID 当作本地路径。",
            "tool_timeout": "先核对执行结果，避免重复提交有副作用的操作。",
            "tool_execution_failed": "根据具体执行错误调整输入或改用其他可用工具，不要重复相同调用。",
        }.get(self.recovery_code)
        if recovery:
            hint += recovery
        if SEARCH in names:
            hint += "缺少能力时先用 tool_search 按任务检索延迟加载的工具。"
        if "write_todos" in names:
            hint += (
                "多步骤任务先用 write_todos 建立可核验的完整计划，每次只推进一个进行中步骤。"
                "完成步骤、失败或收到补充要求后更新清单，保留已完成工作，最终核对每个交付项。简单问答跳过计划。"
            )
        if "ask_user_question" in names:
            hint += (
                "仅在缺失信息会影响执行结果且无法自行核实时，先调用 ask_user_question。"
                "将相关问题一次问清，提供具体可选项，收到答案前不执行有歧义的操作。不要重复已回答的问题。"
            )
        elif names:
            hint += "关键信息不明确时先向用户简短提问，不要猜测执行。"
        if names:
            hint += (
                "交付前逐项核对最新要求、实际工具结果与验证记录。"
                "可安全补齐的先补齐，明确区分已验证、未验证和受阻项。"
            )
        if self.phase == "replan":
            hint += "能力探测已结束。重新规划，使用现有授权能力完成可行部分，不得绕过拒绝或扩大操作范围。"
        if self.phase == "fallback" or not names:
            hint += "本轮直接用文字交付可用成果，说明未完成部分及所需条件，不得声称已执行工具或生成文件。"
        if self.reason in {"denied", "unavailable", "probe_limit"} and self.missing_tools:
            hint += (
                "以下工具不可用或未授权："
                + "、".join(self.missing_tools[:8])
                + "。只说明已确认的阻断原因，区分注册、绑定、依赖和策略，不要推测需要新增权限。"
            )
        if messages and messages[0]["role"] == "system" and isinstance(messages[0]["content"], str):
            return [{**messages[0], "content": messages[0]["content"] + "\n\n" + hint}, *messages[1:]]
        return [{"role": "system", "content": hint}, *messages]
