"""Tool selection is independent of policy. Scope never grants permissions."""

from dataclasses import dataclass
from typing import Any, Literal

from app.core.errors import ErrorCode

Scope = Literal["all_allowed", "allowlist", "none"]


def scope_of(agent) -> Scope:
    return getattr(agent, "tool_scope", None) or ("allowlist" if agent.tool_names else "all_allowed")


def permits(agent, name: str) -> bool:
    mode = scope_of(agent)
    return mode == "all_allowed" or (mode == "allowlist" and name in (agent.tool_names or ()))


def blockers(agent, tool, decision, dependencies=()) -> list[str]:
    reasons = []
    if not tool.enabled:
        reasons.append("disabled")
    if agent is not None and not permits(agent, tool.name):
        reasons.append("unbound" if scope_of(agent) == "allowlist" else "scope_disabled")
    if decision is not None and not decision.allowed:
        reasons.append("policy")
    if dependencies:
        reasons.append("dependencies")
    return reasons


_CODES = {
    "disabled": ErrorCode.TOOL_DISABLED,
    "unbound": ErrorCode.TOOL_NOT_BOUND,
    "scope_disabled": ErrorCode.TOOL_NOT_BOUND,
    "policy": ErrorCode.POLICY_DENIED,
    "dependencies": ErrorCode.DEPENDENCY_MISSING,
}


@dataclass(frozen=True)
class ToolAccess:
    decision: Any
    reasons: tuple[str, ...]
    bound: bool
    requires_approval: bool

    @property
    def available(self) -> bool:
        return not self.reasons

    @property
    def error_code(self) -> str | None:
        return _CODES[self.reasons[0]] if self.reasons else None


def resolve_access(engine, agent, tool, missing=(), *, dispatch=False, agent_id=None) -> ToolAccess:
    """Compute the shared static gate. Task scope, execution context and approvals still apply."""
    decision = None
    if tool.enabled:
        decision = engine.evaluate_tool(
            agent_id=agent.id if agent is not None else agent_id, tool=tool, team_dispatch=dispatch
        )
    reasons = blockers(agent, tool, decision, missing)
    if agent is None and agent_id:
        reasons.insert(0, "unbound")
    return ToolAccess(
        decision=decision,
        reasons=tuple(reasons),
        bound="unbound" not in reasons and "scope_disabled" not in reasons,
        requires_approval=bool(
            tool.requires_approval or tool.approval_flow_id or getattr(decision, "approval_flow_id", None)
        ),
    )
