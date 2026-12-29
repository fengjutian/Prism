"""Tool selection is independent of policy. Scope never grants permissions."""

from typing import Literal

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
    if not permits(agent, tool.name):
        reasons.append("unbound" if scope_of(agent) == "allowlist" else "scope_disabled")
    if decision is not None and not decision.allowed:
        reasons.append("policy")
    if dependencies:
        reasons.append("dependencies")
    return reasons

