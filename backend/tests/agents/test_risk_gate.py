"""主动风险干预的用例（backlog 231）。

三类风险各自的触发条件与处置：
权限漂移（计划里的工具现在不可用）、高风险动作（不可逆 / 对外 / 操作真实桌面）、
预算异常（剩下的预算不够跑完剩下的阶段）。

还有一条**边界**必须钉住：闸门只在分阶段模式下生效。
一次性运行（没有阶段）不拦任何东西——平台原有的策略引擎与审批链照常工作。
"""

from __future__ import annotations

from typing import Any

from app.db.session import SessionLocal
from app.models.entities import ToolApproval
from app.services.agents.planning import goal_plan
from app.services.agents.tools import risk_gate


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, event_type: str, **payload) -> None:
        self.events.append((event_type, payload))


class _Run:
    agent_id = "agent-1"
    conversation_id = "conv-1"


class _State:
    """只带风险闸真正用到的那几个字段。"""

    def __init__(self, *, tokens: int = 0, tools: list[str] | None = None) -> None:
        self.run = _Run()
        self.run_id = "run-1"
        self.recorder = _Recorder()
        self.estimated_tokens = tokens
        self.prompt_tokens = None
        self.completion_tokens = None
        self.tokens_complete = True
        self.user_message = type("M", (), {"content": "目标"})()
        self.tool_names = list(tools or [])
        self.deferred_specs: list[dict] = []


class _Ctx:
    def __init__(self, **data: Any) -> None:
        self.data: dict[str, Any] = dict(data)
        self.turn = 3
        self.start_turn = 1
        self.tools: list[dict] = []


def _plan(*stages: str) -> dict[str, Any]:
    plan = goal_plan.new_plan("目标")
    plan["stages"] = [
        {"id": f"s{i + 1}", "title": title, "criteria": [], "depends_on": [], "status": goal_plan.PENDING}
        for i, title in enumerate(stages)
    ]
    return plan


def _step(tool: str, *, needs_authorization: bool = False, purpose: str = "") -> dict[str, Any]:
    return {
        "index": 1,
        "tool": tool,
        "purpose": purpose,
        "stage": "s1",
        "needs_authorization": needs_authorization,
        "status": "pending",
    }


def test_risk_class_labels_the_dangerous_tools():
    assert risk_gate.risk_class("shell.exec") == "irreversible"
    assert risk_gate.risk_class("local_directory.move") == "irreversible"
    assert risk_gate.risk_class("computer.type") == "desktop_input"
    assert risk_gate.risk_class("channel.push") == "outbound"
    # 跑脚本在托管工作区/沙箱里跑，有边界，而且平台的自动验收就靠它，
    # 所以归到「执行」而不是「不可逆」——不可逆那组会被闸门拦下来。
    assert risk_gate.risk_class("workspace.run_script") == "execute"
    assert risk_gate.risk_class("local_directory.edit") == "write"
    assert risk_gate.risk_class("current_time") == ""


def test_a_one_shot_run_is_never_gated():
    """没有阶段 = 一次性运行：闸门不介入，既有流程一步都不许变。"""
    ctx = _Ctx()
    for tool in ("shell.exec", "local_directory.move", "computer.type", "channel.push", "local_directory.edit"):
        assert risk_gate.inspect(ctx, _State(), tool)["risk"] == risk_gate.RISK_NONE


def test_a_planned_tool_that_is_no_longer_available_is_a_permission_drift():
    plan = _plan("阶段一")
    plan["steps"] = [_step("shell.exec")]
    ctx = _Ctx()
    state = _State(tools=["local_directory.read"])
    risk = risk_gate.inspect(ctx, state, "shell.exec", plan=plan)
    assert risk["risk"] == risk_gate.RISK_PERMISSION
    assert risk["options"]


def test_a_planned_tool_that_is_still_available_is_not_a_permission_drift():
    plan = _plan("阶段一")
    plan["steps"] = [_step("shell.exec")]
    ctx = _Ctx()
    state = _State(tools=["shell.exec", "local_directory.read"])
    # 权限没变，但 shell.exec 本身是高风险动作 → 换一类风险，不是权限漂移。
    risk = risk_gate.inspect(ctx, state, "shell.exec", plan=plan)
    assert risk["risk"] == risk_gate.RISK_HIGH


def test_a_tool_the_plan_never_mentioned_is_not_a_permission_drift():
    plan = _plan("阶段一")
    plan["steps"] = [_step("local_directory.read")]
    ctx = _Ctx()
    state = _State(tools=["local_directory.read"])
    risk = risk_gate.inspect(ctx, state, "shell.exec", plan=plan)
    assert risk["risk"] == risk_gate.RISK_HIGH


def test_a_high_risk_tool_pauses_once_per_stage():
    ctx = _Ctx()
    state = _State(tools=["shell.exec"])
    plan = _plan("阶段一")
    first = risk_gate.inspect(ctx, state, "shell.exec", plan=plan)
    assert first["risk"] == risk_gate.RISK_HIGH
    assert first["detail"]["class"] == "irreversible"
    risk_gate.acknowledge(ctx, stage_id="s1", tool_name="shell.exec")
    second = risk_gate.inspect(ctx, state, "shell.exec", plan=plan)
    assert second["risk"] == risk_gate.RISK_NONE


def test_ordinary_write_tools_are_not_risk_gated():
    ctx = _Ctx()
    plan = _plan("阶段一")
    risk = risk_gate.inspect(ctx, _State(tools=["local_directory.edit"]), "local_directory.edit", plan=plan)
    assert risk["risk"] == risk_gate.RISK_NONE


def test_running_a_managed_script_is_not_risk_gated():
    """平台的自动验收靠跑测试与构建；拦它等于把交付流程全变成人工确认。"""
    ctx = _Ctx()
    plan = _plan("阶段一")
    risk = risk_gate.inspect(ctx, _State(tools=["workspace.run_script"]), "workspace.run_script", plan=plan)
    assert risk["risk"] == risk_gate.RISK_NONE


def test_desktop_input_is_high_risk():
    ctx = _Ctx()
    plan = _plan("阶段一")
    risk = risk_gate.inspect(ctx, _State(tools=["computer.type"]), "computer.type", plan=plan)
    assert risk["risk"] == risk_gate.RISK_HIGH
    assert risk["detail"]["class"] == "desktop_input"


def test_a_near_exhausted_budget_is_not_a_risk(monkeypatch):
    """平台自己就是硬保险丝（超预算直接停），闸门不重复拦。

    拦在这里会把本来能跑完的运行卡成 `waiting_approval`。
    """
    monkeypatch.setattr(
        risk_gate.runtime_config, "get_setting", lambda key, *a, **k: 1000 if key == "max_tokens_per_run" else 0
    )
    ctx = _Ctx()
    plan = _plan("甲", "乙")
    risk = risk_gate.inspect(ctx, _State(tokens=950), "current_time", plan=plan)
    assert risk["risk"] == risk_gate.RISK_NONE


def test_a_budget_that_cannot_finish_the_plan_is_a_budget_anomaly(monkeypatch):
    monkeypatch.setattr(
        risk_gate.runtime_config, "get_setting", lambda key, *a, **k: 1000 if key == "max_tokens_per_run" else 0
    )
    ctx = _Ctx()
    plan = _plan("已完成的", "还要三个")
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED)
    plan["stages"].append(
        {"id": "s3", "title": "还要三个", "criteria": [], "depends_on": [], "status": goal_plan.PENDING}
    )
    plan["stages"].append(
        {"id": "s4", "title": "还要三个", "criteria": [], "depends_on": [], "status": goal_plan.PENDING}
    )
    # 已通过 1 个阶段却已经烧掉 800 token，剩下 3 个阶段按同样速度要 2400。
    risk = risk_gate.inspect(ctx, _State(tokens=800), "current_time", plan=plan)
    assert risk["risk"] == risk_gate.RISK_BUDGET
    assert risk["detail"]["scope"] == "projection"


def test_reported_tokens_are_used_instead_of_the_estimate(monkeypatch):
    """「已花多少」按真实用量算，不按估算值算。

    估算值把「这一轮要发的提示词」也算进去了，拿它当「已花」会得出
    「刚开工就快超预算」的结论。
    """
    monkeypatch.setattr(
        risk_gate.runtime_config, "get_setting", lambda key, *a, **k: 1000 if key == "max_tokens_per_run" else 0
    )
    ctx = _Ctx()
    plan = _plan("已完成的", "还要三个")
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED)
    state = _State(tokens=5000)
    state.prompt_tokens = 100
    state.completion_tokens = 50
    risk = risk_gate.inspect(ctx, state, "current_time", plan=plan)
    assert risk["risk"] == risk_gate.RISK_NONE


def test_a_healthy_budget_is_not_a_risk(monkeypatch):
    monkeypatch.setattr(
        risk_gate.runtime_config, "get_setting", lambda key, *a, **k: 1000 if key == "max_tokens_per_run" else 0
    )
    ctx = _Ctx()
    plan = _plan("甲", "乙")
    risk = risk_gate.inspect(ctx, _State(tokens=10), "current_time", plan=plan)
    assert risk["risk"] == risk_gate.RISK_NONE


def test_describe_carries_the_reason_and_the_options():
    ctx = _Ctx()
    plan = _plan("阶段一")
    risk = risk_gate.inspect(ctx, _State(tools=["shell.exec"]), "shell.exec", plan=plan)
    text = risk_gate.describe(risk)
    assert "不可逆" in text or "对外" in text
    assert "可选处置" in text


def test_a_step_marked_as_needing_authorization_pauses_before_it_runs():
    ctx = _Ctx()
    plan = _plan("甲")
    plan["steps"] = [_step("shell.exec", needs_authorization=True, purpose="跑一条命令")]
    risk = risk_gate.inspect(ctx, _State(tools=["shell.exec"]), "shell.exec", plan=plan)
    assert risk["risk"] == risk_gate.RISK_AUTHORIZATION
    assert risk["detail"]["purpose"] == "跑一条命令"
    assert any(item["id"] == "grant" for item in risk["options"])


def test_gateway_move_check_preserves_explicit_plan_authorization():
    tool = "local_directory.move"
    plan = _plan("甲")
    state = _State(tools=[tool])
    for required in (False, True):
        plan["steps"] = [_step(tool, needs_authorization=required)]
        risk = risk_gate.inspect(_Ctx(), state, tool, plan=plan, defer_move_to_gateway=True)
        assert bool(risk["risk"]) == required


def test_a_step_without_authorization_does_not_pause():
    ctx = _Ctx()
    plan = _plan("甲")
    plan["steps"] = [_step("current_time")]
    risk = risk_gate.inspect(ctx, _State(tools=["current_time"]), "current_time", plan=plan)
    assert risk["risk"] == risk_gate.RISK_NONE


def test_approval_explains_active_step_without_changing_replayed_arguments():
    plan = _plan("交付文件")
    plan["steps"] = [_step("local_directory.move", purpose="将最终文件移到交付目录")]
    ctx = _Ctx(goal_plan=plan, report_todos=[{"status": "in_progress", "content": "整理交付物"}])
    state = _State(tools=["local_directory.move"])
    risk = risk_gate.inspect(ctx, state, "local_directory.move", plan=plan)
    args = {"path": "a.vsdx", "destination": "out/a.vsdx"}
    with SessionLocal() as db:
        key = risk_gate.request_approval(db, ctx, state, "local_directory.move", risk, arguments=args)
        row = db.get(ToolApproval, key)
        assert row.arguments == args
        assert row.steps[0]["purpose"] == "将最终文件移到交付目录"
        assert row.steps[0]["task_context"] == "整理交付物"
        assert "可选处置" not in row.current_step_title


def test_the_approval_carries_the_real_arguments_and_the_call_id():
    """审批通过后平台会用这条记录里的参数**重放**这次调用。

    所以参数必须原样保存（存脱敏值会让工具按脱敏后的参数执行），
    而且必须带 `call_id`——续跑靠它精确匹配检查点里那条待执行的调用。
    """
    ctx = _Ctx()
    state = _State(tools=["computer.type"])
    plan = _plan("阶段一")
    risk = risk_gate.inspect(ctx, state, "computer.type", plan=plan)
    assert risk["risk"] == risk_gate.RISK_HIGH
    with SessionLocal() as db:
        approval_id = risk_gate.request_approval(
            db,
            ctx,
            state,
            "computer.type",
            risk,
            arguments={"text": "我的密码"},
            call_id="call-42",
        )
        db.commit()
        row = db.get(ToolApproval, approval_id)
    assert row is not None
    assert row.call_id == "call-42"
    assert row.arguments == {"text": "我的密码"}
    assert row.tool_name == "computer.type"
    assert row.status == risk_gate.APPROVAL_PENDING
