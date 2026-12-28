"""Choose registered models without changing the agent or bypassing the gateway."""

import re

from app.core.config import settings
from app.core.tenancy import current_tenant
from app.services.model_providers.registry import get_registry


def complex_request(text):
    if not settings.auto_acceptance or len(text) > 8000:
        return False
    if re.search(
        r"只读|仅分析|只分析|不要执行|如何|怎么|是否|[?？]\s*$|\b(?:explain|how to|do not)\b", text, re.I
    ):
        return False
    action = re.search(
        r"开发|创建|实现|生成|编写|复刻|交付|重构|修复|构建|\b(?:create|implement|build|write|fix)\b", text, re.I
    )
    parts = [p for p in re.split(r"[，,；;、\n。]|然后|最后|\bthen\b", text, flags=re.I) if p.strip()]
    return bool(action and len(parts) >= 3)


def select_model(state, d, phase):
    base = state.agent.model
    routes = settings.execution_model_routes.get(current_tenant(), {}).get(base, {})
    if d.get("restricted") or any(
        reason in {"budget", "authorization"} for reason in d.get("failures", {}).values()
    ):
        return base
    if phase == "execution" and getattr(state, "has_images", False) and routes.get("vision"):
        phase = "vision"
    if phase == "execution" and d.get("escalated_from") != base:
        goal = d.get("goal") or getattr(getattr(state, "user_message", None), "content", "")
        if (
            routes.get("complex")
            and complex_request(goal)
            and not d.get("failure_streak")
            and not d.get("review_retry")
        ):
            phase = "complex"
        previous = d.get("supplemented")
        repeated = isinstance(previous, dict) and previous.get("attempt", 0) >= 2
        if phase == "execution" and d.get("failure_streak", 0) < 2 and not d.get("review_retry") and not repeated:
            return base
        if d.get("escalations", 0) >= 1:
            return base
    target = routes.get(phase)
    if not target or target == base:
        return base
    registry = get_registry()
    route = registry.route_for(target)
    if not route or route.match != target or not registry.candidates(target):
        state.recorder.event("task.route_unavailable", phase=phase)
        return base
    if (
        phase in {"execution", "vision", "complex"}
        and getattr(state, "has_images", False)
        and not registry.supports_vision(target)
    ):
        return base
    if phase == "execution":
        if d.get("escalated_from") == base:
            return target
        d["escalated_from"] = base
        d["escalations"] = 1
    state.recorder.event("task.model_routed", phase=phase, source=base, model=target)
    return target
