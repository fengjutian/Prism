"""主动风险干预（backlog 231）。

**在执行之前**发现风险就停下来，并把原因和处置选项摆给用户。

平台原有的治理是**事后**的：工具自己带 `requires_approval`，审批在调用前拦一道。
但有一类风险是审批链看不见的——

- **权限变化**：计划是按「当时的权限」做的，执行到一半权限变了
  （某个工具被撤了、某个绑定被改了），按旧计划继续跑就是在越权；
- **高风险操作**：不可逆或对外的动作（执行任意命令、把文件搬走、
  操作真实桌面、把消息发到真人所在的地方）——审批链只看「要不要人批」，
  不看「这个阶段有没有为它准备好」；
- **预算异常**：剩下的预算已经不够跑完剩下的阶段。

三者都用同一条原则：**先停下来问，再继续**。停下来不是拒绝——
停下来是把「为什么停」和「你可以选什么」交给人。

**闸门只在分阶段模式下生效。** 没有阶段就是一次性运行，
闸门没有「这一步是不是这个阶段该做的」这个上下文可依据，
而误伤的代价和分阶段模式一样高（多一次人工暂停，还会把本来能跑完的
交付卡成 `waiting_approval`）。所以没有计划时不介入：
这是有意取舍——宁可少拦，不可误伤。平台原有的策略引擎与审批链
在一次性运行里照常工作，它们的判断没有被削弱。
"""

from __future__ import annotations

from typing import Any

from prism_harness.context import RunContext
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.models.entities import ToolApproval
from app.services.agents.delivery.completion_gate import WRITE_TOOLS
from app.services.agents.planning import goal_plan
from app.services.agents.runtime.run_state import RunState
from app.services.governance.approvals import APPROVAL_PENDING, expiry_from_now

RISK_NONE = ""
RISK_PERMISSION = "permission_drift"
RISK_AUTHORIZATION = "needs_authorization"
RISK_HIGH = "high_risk"
RISK_BUDGET = "budget_anomaly"

#: 不可逆或对外的工具。普通写操作不在这里——它们已经走审批链了，
#: 再拦一道只会让人多点一次。
HOST_COMMAND_TOOLS = frozenset({"shell.exec"})
FILE_MOVE_TOOLS = frozenset({"local_directory.move"})
HIGH_RISK_TOOLS = HOST_COMMAND_TOOLS | FILE_MOVE_TOOLS
#: 会操作真实桌面的工具（键鼠输入）。电脑控制能力默认关，
#: 一旦打开就是最高一级的执行能力，必须逐次过风险闸。
DESKTOP_INPUT_TOOLS = frozenset({"computer.click", "computer.type", "computer.key"})
#: 对外发消息（发到真人所在的地方）。
OUTBOUND_TOOLS = frozenset({"channel.push", "channel.send", "channel.message"})
#: 在托管工作区 / 沙箱里跑脚本。它们有边界（工作区内、沙箱内、无网），
#: 而且平台的自动验收就靠它们跑测试与构建，所以**不拦**。
SCRIPT_TOOLS = frozenset({"workspace.run_script", "workspace.managed_run"})

#: 会触发人工暂停的风险类别。
#:
#: `execute`（跑脚本）与 `write`（普通写）不在其中：前者有沙箱与策略规则兜底，
#: 后者本来就走审批链。拦它们等于把既有流程全变成「先点一次再说」。
GATED_CLASSES = frozenset({"desktop_input", "outbound", "irreversible"})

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
    if tool_name in SCRIPT_TOOLS:
        return "execute"
    if tool_name in WRITE_TOOLS:
        return "write"
    return ""


def _no_risk() -> dict[str, Any]:
    return {"risk": RISK_NONE, "reason": "", "detail": {}, "options": []}


def _available_tools(state: RunState) -> set[str]:
    """本次运行现在能用的工具。"""
    return set(
        goal_plan.available_tools(getattr(state, "tool_names", None), getattr(state, "deferred_specs", None))
    )


def _spent_tokens(state: RunState) -> int:
    """已经花掉的 token（口径与平台一致，见 `goal_plan.spent_tokens`）。"""
    return goal_plan.spent_tokens(state)


def _permission_drift(plan: dict[str, Any], state: RunState, tool_name: str) -> dict[str, Any]:
    """计划里声明要用的工具，现在不在可用清单里。"""
    steps = [step for step in (plan.get("steps") or []) if isinstance(step, dict)]
    if not any(str(step.get("tool") or "") == tool_name for step in steps):
        return _no_risk()
    available = _available_tools(state)
    if not available or tool_name in available:
        return _no_risk()
    planned = plan.get("planned_tools")
    if not isinstance(planned, list):
        planned = []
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
    if kind not in GATED_CLASSES:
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
    """剩下的预算已经不够跑完剩下的阶段。

    只判这一档，不判「快到 90% 了」：平台自己的 `max_tokens_per_run`
    已经是硬保险丝（超了直接停），再插一道人工暂停只会把本来能跑完的
    运行卡成待审批。有价值的是**外推**——按已通过阶段的平均消耗算，
    剩下的阶段根本跑不完，这时候该由人决定「缩小范围」还是「停」。
    """
    limit = int(runtime_config.get_setting("max_tokens_per_run") or 0)
    if limit <= 0:
        return _no_risk()
    used = _spent_tokens(state)
    summary = goal_plan.plan_summary(plan)
    remaining = int(summary.get("total", 0)) - int(summary.get("passed", 0))
    passed = int(summary.get("passed", 0))
    if remaining <= 0 or passed <= 0 or used <= 0:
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
    defer_move_to_gateway: bool = False,
) -> dict[str, Any]:
    """执行前的风险检查。

    返回 ``{"risk": "", ...}`` 表示没有风险。检查顺序是
    **权限 → 额外授权 → 高风险 → 预算**：权限不对的话，
    后面三条的结论都没意义；额外授权比「动作危险」更具体，所以在前。

    没有阶段（一次性运行）时一律不拦——理由见模块说明。
    """
    active: dict[str, Any] = plan if isinstance(plan, dict) else {}
    if not active.get("stages"):
        return _no_risk()
    drift = _permission_drift(active, state, tool_name)
    if drift["risk"]:
        return drift
    authorization = _plan_authorization(active, tool_name)
    if authorization["risk"]:
        return authorization
    if defer_move_to_gateway and tool_name in FILE_MOVE_TOOLS:
        # The gateway checks both final paths after policy hooks have run.
        return _budget_anomaly(state, active)
    stage = goal_plan.current_stage(active)
    stage_id = str(stage.get("id")) if stage else ""
    high = _high_risk(ctx, tool_name, stage_id=stage_id)
    if high["risk"]:
        return high
    return _budget_anomaly(state, active)


def acknowledge(ctx: RunContext, *, stage_id: str, tool_name: str) -> None:
    """记录一次处置：本阶段内不再重复拦同一类风险。"""
    kind = risk_class(tool_name)
    if kind not in GATED_CLASSES:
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


def request_approval(
    db: Session,
    ctx: RunContext,
    state: RunState,
    tool_name: str,
    risk: dict[str, Any],
    *,
    arguments: dict[str, Any] | None = None,
    call_id: str = "",
) -> str:
    """为一次风险建一条待审批记录，返回 approval_id。

    复用既有的 HITL 审批链：审批通过后运行从检查点续跑并执行这次调用，
    拒绝则把「被拒绝」作为工具结果回灌给模型。现场、检查点、审计全都现成。

    **参数原样保存**：审批通过后平台会用这条记录里的参数**重放**这次工具调用
    （见 `api/v1/governance/approval.py`），存脱敏值会让工具按脱敏后的参数执行。
    平台对所有工具都是这个口径——审批人有权看到「要执行什么」。

    **``call_id`` 必须带上**：续跑时靠它精确匹配检查点里那条待执行的调用
    （见 ``ToolApproval.call_id``）。漏了它，续跑会匹配不上、这次调用要么
    被重复执行要么结果回灌错位。

    ``invocation_id`` 留空是对的：风险闸在**网关派发之前**就拦下了，
    这时还不存在调用记录，没有可复用的。
    """
    # The approval API accepts approve/reject, not every option suggested by the planner.
    title = tool_name if risk.get("risk") == RISK_HIGH else str(risk.get("reason") or tool_name)
    title = title[:120]
    current = next(
        (
            item.get("content")
            for item in ctx.data.get("report_todos", [])
            if isinstance(item, dict)
            and item.get("status") == "in_progress"
            and isinstance(item.get("content"), str)
        ),
        None,
    )
    detail = risk.get("detail") or {}
    purpose = detail.get("purpose")
    if not purpose and detail.get("stage"):
        plan = ctx.data.get("goal_plan") or {}
        matches = [
            step.get("purpose")
            for step in plan.get("steps") or []
            if isinstance(step, dict)
            and step.get("tool") == tool_name
            and step.get("stage") == detail["stage"]
            and step.get("status") in {"pending", "in_progress"}
        ]
        if len(matches) == 1:
            purpose = matches[0]
    approval = ToolApproval(
        run_id=state.run_id,
        invocation_id=None,
        agent_id=state.run.agent_id,
        conversation_id=state.run.conversation_id,
        tool_name=tool_name,
        call_id=call_id or None,
        arguments=dict(arguments or {}),
        flow_id=None,
        steps=[
            {
                "seq": 1,
                "title": title,
                **({"task_context": current[:300]} if current else {}),
                **({"purpose": purpose[:300]} if isinstance(purpose, str) and purpose else {}),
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
