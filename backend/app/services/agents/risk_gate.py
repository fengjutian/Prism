"""主动风险干预（backlog 231）。

**在执行之前**发现风险就停下来，并把原因和处置选项摆给用户。

平台原有的治理是**事后**的：工具自己带 `requires_approval`，审批在调用前拦一道。
但有一类风险是审批链看不见的——

- **权限变化**：计划是按「当时的权限」做的，执行到一半权限变了
  （某个工具被撤了、某个绑定被改了），按旧计划继续跑就是在越权；
- **高风险操作**：不可逆或对外的动作（执行任意命令、把文件搬走、
  操作真实桌面、把消息发到真人所在的地方）——审批链只看「要不要人批」，
  不看「这个阶段有没有为它准备好」；
- **预算异常**：token 快烧完了，或者剩下的预算已经不够跑完剩下的阶段。

三者都用同一条原则：**先停下来问，再继续**。停下来不是拒绝——
停下来是把「为什么停」和「你可以选什么」交给人。
"""

from __future__ import annotations

from typing import Any

from prism_harness.context import RunContext
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.models.entities import ToolApproval
from app.services.agents import goal_plan
from app.services.agents.completion_gate import TEST_TOOLS, WRITE_TOOLS
from app.services.agents.run_state import RunState
from app.services.governance.approvals import APPROVAL_PENDING, expiry_from_now

RISK_NONE = ""
RISK_PERMISSION = "permission_drift"
RISK_AUTHORIZATION = "needs_authorization"
RISK_HIGH = "high_risk"
RISK_BUDGET = "budget_anomaly"

#: 不可逆或对外的工具。普通写操作不在这里——它们已经走审批链了，
#: 再拦一道只会让人多点一次。
HIGH_RISK_TOOLS = frozenset(
    {
        "shell.exec",
        "local_directory.move",
        "workspace.run_script",
        "workspace.managed_run",
    }
)
#: 会操作真实桌面的工具（键鼠输入）。电脑控制能力默认关，
#: 一旦打开就是最高一级的执行能力，必须逐次过风险闸。
DESKTOP_INPUT_TOOLS = frozenset({"computer.click", "computer.type", "computer.key"})
#: 对外发消息（发到真人所在的地方）。
OUTBOUND_TOOLS = frozenset({"channel.push", "channel.send", "channel.message"})

#: 处置选项。给的是「人能看懂的选择」，不是错误码。
_OPTIONS: dict[str, list[dict[str, str]]] = {
    RISK_PERMISSION: [
        {"id": "replan", "label": "按当前权限重新规划"},
        {"id": "stop", "label": "停止并保留现场"},
    ],
    RISK_AUTHORIZATION: [
        {"id": "grant", "label": "授权这一步"},
        {"id": "skip", "label": "跳过这一步"},
        {"id": "stop", "label": "停止并保留现场"},
    ],
    RISK_HIGH: [
        {"id": "once", "label": "这一次允许"},
        {"id": "stage", "label": "本阶段内都允许"},
        {"id": "stop", "label": "停止并保留现场"},
    ],
    RISK_BUDGET: [
        {"id": "scope", "label": "只完成当前阶段"},
        {"id": "stop", "label": "停止并保留现场"},
    ],
}


def risk_class(tool_name: str) -> str:
    """工具属于哪一类风险（空串 = 没有额外风险）。"""
    if tool_name in DESKTOP_INPUT_TOOLS:
        return "desktop_input"
    if tool_name in OUTBOUND_TOOLS:
        return "outbound"
    if tool_name in HIGH_RISK_TOOLS:
        return "irreversible"
    if tool_name in TEST_TOOLS:
        return "execute"
    if tool_name in WRITE_TOOLS:
        return "write"
    return ""


def _no_risk() -> dict[str, Any]:
    return {"risk": RISK_NONE, "reason": "", "detail": {}, "options": []}


def _permission_drift(ctx: RunContext, tool_name: str) -> dict[str, Any]:
    """计划是按当时的权限做的，现在这个工具不在那批里。"""
    planned = ctx.data.get("planned_tools")
    if not isinstance(planned, list) or not planned:
        return _no_risk()
    if tool_name in planned:
        return _no_risk()
    return {
        "risk": RISK_PERMISSION,
        "reason": "执行期间工具权限发生变化，计划里的工具现在不可用",
        "detail": {"tool": tool_name, "planned_count": len(planned)},
        "options": _OPTIONS[RISK_PERMISSION],
    }


def _high_risk(ctx: RunContext, tool_name: str, *, stage_id: str) -> dict[str, Any]:
    """高风险工具在阶段里第一次出现时停一次。

    停过一次并被处置过（同一阶段内）就不再重复拦——否则一个阶段里
    连续十次执行同一条命令会被问十次。
    """
    kind = risk_class(tool_name)
    if not kind or kind == "write":
        return _no_risk()
    acks = ctx.data.setdefault("risk_acks", [])
    key = f"{stage_id}:{kind}:{tool_name}"
    if key in acks:
        return _no_risk()
    return {
        "risk": RISK_HIGH,
        "reason": "这一步是不可逆或对外的动作，需要先确认",
        "detail": {"tool": tool_name, "class": kind, "stage": stage_id},
        "options": _OPTIONS[RISK_HIGH],
    }


def _budget_anomaly(state: RunState, plan: dict[str, Any]) -> dict[str, Any]:
    """预算快烧完了，或者剩下的预算不够跑完剩下的阶段。"""
    limit = int(runtime_config.get_setting("max_tokens_per_run") or 0)
    if limit <= 0:
        return _no_risk()
    used = int(state.estimated_tokens or 0)
    if used >= limit * 9 // 10:
        return {
            "risk": RISK_BUDGET,
            "reason": "本次运行的 token 预算即将耗尽",
            "detail": {"used": used, "limit": limit, "scope": "total"},
            "options": _OPTIONS[RISK_BUDGET],
        }
    summary = goal_plan.plan_summary(plan) if plan else {}
    remaining = int(summary.get("total", 0)) - int(summary.get("passed", 0))
    if remaining <= 0:
        return _no_risk()
    passed = int(summary.get("passed", 0))
    if passed <= 0:
        return _no_risk()
    # 每个已通过阶段平均烧了多少 token → 剩下这些阶段大概还要多少。
    per_stage = used / passed
    projected = int(per_stage * remaining)
    if used + projected <= limit:
        return _no_risk()
    return {
        "risk": RISK_BUDGET,
        "reason": "剩余预算不足以完成剩下的阶段",
        "detail": {
            "used": used,
            "limit": limit,
            "remaining_stages": remaining,
            "projected": projected,
            "scope": "projection",
        },
        "options": _OPTIONS[RISK_BUDGET],
    }


def _plan_authorization(plan: dict[str, Any], tool_name: str) -> dict[str, Any]:
    """计划里这一步被标记为「需要额外授权」→ 执行前先问人。

    这是 backlog 224 的那半句：「涉及额外授权时先暂停」。
    标记来自两处：模型自己声明的，以及「这个工具根本不在本轮可用清单里」。
    """
    for step in plan.get("steps") or []:
        if not isinstance(step, dict) or not step.get("needs_authorization"):
            continue
        if step.get("tool") != tool_name:
            continue
        return {
            "risk": RISK_AUTHORIZATION,
            "reason": "这一步在执行计划里被标记为需要额外授权",
            "detail": {
                "tool": tool_name,
                "stage": step.get("stage"),
                "purpose": step.get("purpose"),
            },
            "options": _OPTIONS[RISK_AUTHORIZATION],
        }
    return _no_risk()


def inspect(
    ctx: RunContext,
    state: RunState,
    tool_name: str,
    *,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行前的风险检查。

    返回 ``{"risk": "", ...}`` 表示没有风险。检查顺序是
    **权限 → 额外授权 → 高风险 → 预算**：权限不对的话，
    后面三条的结论都没意义；额外授权比「动作危险」更具体，所以在前。
    """
    drift = _permission_drift(ctx, tool_name)
    if drift["risk"]:
        return drift
    if plan:
        authorization = _plan_authorization(plan, tool_name)
        if authorization["risk"]:
            return authorization
    stage = goal_plan.current_stage(plan) if plan else None
    stage_id = str(stage.get("id")) if stage else ""
    high = _high_risk(ctx, tool_name, stage_id=stage_id)
    if high["risk"]:
        return high
    return _budget_anomaly(state, plan or {})


def acknowledge(ctx: RunContext, *, stage_id: str, tool_name: str) -> None:
    """记录一次处置：本阶段内不再重复拦同一类风险。"""
    kind = risk_class(tool_name)
    if not kind:
        return
    acks = ctx.data.setdefault("risk_acks", [])
    key = f"{stage_id}:{kind}:{tool_name}"
    if key not in acks:
        acks.append(key)


def describe(risk: dict[str, Any]) -> str:
    """把风险写成一句能直接给用户看的话（原因 + 处置选项）。"""
    reason = str(risk.get("reason") or "检测到风险")
    options = "、".join(str(item.get("label") or "") for item in risk.get("options") or [])
    if not options:
        return reason
    return f"{reason}（可选处置：{options}）"


def _redacted_arguments(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """审批记录里存一份脱敏后的参数。

    键鼠输入类工具的 `text` 是用户正在输入的内容（可能是密码），
    不该原样落进审批表——审批只需要知道「要做什么」，不需要知道「打了什么字」。
    """
    if tool_name not in DESKTOP_INPUT_TOOLS:
        return dict(arguments)
    safe = dict(arguments)
    if "text" in safe:
        safe["text"] = f"<{len(str(safe['text']))} 字符>"
    return safe


def request_approval(
    db: Session,
    ctx: RunContext,
    state: RunState,
    tool_name: str,
    risk: dict[str, Any],
    *,
    arguments: dict[str, Any] | None = None,
) -> str:
    """为一次风险建一条待审批记录，返回 approval_id。

    复用既有的 HITL 审批链：审批通过后运行从检查点续跑并执行这次调用，
    拒绝则把「被拒绝」作为工具结果回灌给模型。现场、检查点、审计全都现成。
    """
    title = describe(risk)[:120]
    approval = ToolApproval(
        run_id=state.run_id,
        invocation_id=None,
        agent_id=state.run.agent_id,
        conversation_id=state.run.conversation_id,
        tool_name=tool_name,
        arguments=_redacted_arguments(tool_name, arguments or {}),
        flow_id=None,
        steps=[
            {
                "seq": 1,
                "title": title,
                "required_roles": [],
                "required_user_ids": [],
            }
        ],
        current_step=0,
        expires_at=expiry_from_now(),
        status=APPROVAL_PENDING,
    )
    db.add(approval)
    db.flush()
    state.recorder.event(
        "task.risk",
        risk=risk.get("risk"),
        reason=risk.get("reason"),
        tool=tool_name,
        detail=risk.get("detail"),
        options=[item.get("id") for item in risk.get("options") or []],
        approval_id=approval.id,
        iteration=ctx.turn,
    )
    return approval.id
