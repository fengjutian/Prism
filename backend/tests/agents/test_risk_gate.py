"""主动风险干预的用例（backlog 231）。

三类风险各自的触发条件与处置：
权限漂移（计划里的工具现在不可用）、高风险动作（不可逆 / 对外 / 操作真实桌面）、
预算异常（快烧完了 / 剩下的预算不够跑完剩下的阶段）。
"""

from __future__ import annotations

from typing import Any

from app.services.agents import goal_plan, risk_gate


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

    def __init__(self, *, tokens: int = 0) -> None:
        self.run = _Run()
        self.run_id = "run-1"
        self.recorder = _Recorder()
        self.estimated_tokens = tokens
        self.user_message = type("M", (), {"content": "目标"})()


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


def test_risk_class_labels_the_dangerous_tools():
    assert risk_gate.risk_class("shell.exec") == "irreversible"
    assert risk_gate.risk_class("computer.type") == "desktop_input"
    assert risk_gate.risk_class("channel.push") == "outbound"
    # 跑脚本既在「不可逆」这组里，也在「执行」这组里；不可逆优先。
    assert risk_gate.risk_class("workspace.run_script") == "irreversible"
    assert risk_gate.risk_class("local_directory.edit") == "write"
    assert risk_gate.risk_class("current_time") == ""


def test_no_plan_means_no_permission_drift():
    ctx = _Ctx()
    risk = risk_gate.inspect(ctx, _State(), "current_time")
    assert risk["risk"] == risk_gate.RISK_NONE


def test_a_tool_outside_the_planned_set_is_a_permission_drift():
    ctx = _Ctx(planned_tools=["local_directory.read"])
    risk = risk_gate.inspect(ctx, _State(), "shell.exec")
    assert risk["risk"] == risk_gate.RISK_PERMISSION
    assert risk["options"]


def test_a_planned_tool_is_not_a_permission_drift():
    ctx = _Ctx(planned_tools=["shell.exec"])
    risk = risk_gate.inspect(ctx, _State(), "shell.exec")
    # 权限没变，但 shell.exec 本身是高风险动作 → 换一类风险，不是权限漂移。
    assert risk["risk"] == risk_gate.RISK_HIGH


def test_a_high_risk_tool_pauses_once_per_stage():
    ctx = _Ctx()
    state = _State()
    plan = _plan("阶段一")
    first = risk_gate.inspect(ctx, state, "shell.exec", plan=plan)
    assert first["risk"] == risk_gate.RISK_HIGH
    assert first["detail"]["class"] == "irreversible"
    risk_gate.acknowledge(ctx, stage_id="s1", tool_name="shell.exec")
    second = risk_gate.inspect(ctx, state, "shell.exec", plan=plan)
    assert second["risk"] == risk_gate.RISK_NONE


def test_ordinary_write_tools_are_not_risk_gated():
    ctx = _Ctx()
    risk = risk_gate.inspect(ctx, _State(), "local_directory.edit")
    assert risk["risk"] == risk_gate.RISK_NONE


def test_desktop_input_is_high_risk():
    ctx = _Ctx()
    risk = risk_gate.inspect(ctx, _State(), "computer.type")
    assert risk["risk"] == risk_gate.RISK_HIGH
    assert risk["detail"]["class"] == "desktop_input"


def test_a_near_exhausted_budget_is_a_budget_anomaly(monkeypatch):
    monkeypatch.setattr(
        risk_gate.runtime_config, "get_setting", lambda key, *a, **k: 1000 if key == "max_tokens_per_run" else 0
    )
    ctx = _Ctx()
    risk = risk_gate.inspect(ctx, _State(tokens=950), "current_time")
    assert risk["risk"] == risk_gate.RISK_BUDGET
    assert risk["detail"]["scope"] == "total"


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
    risk = risk_gate.inspect(ctx, _State(), "shell.exec")
    text = risk_gate.describe(risk)
    assert "不可逆" in text or "对外" in text
    assert "可选处置" in text


def test_a_step_marked_as_needing_authorization_pauses_before_it_runs():
    ctx = _Ctx()
    plan = _plan("甲")
    plan["steps"] = [
        {
            "index": 1,
            "tool": "shell.exec",
            "purpose": "跑一条命令",
            "stage": "s1",
            "needs_authorization": True,
            "status": "pending",
        }
    ]
    risk = risk_gate.inspect(ctx, _State(), "shell.exec", plan=plan)
    assert risk["risk"] == risk_gate.RISK_AUTHORIZATION
    assert risk["detail"]["purpose"] == "跑一条命令"
    assert any(item["id"] == "grant" for item in risk["options"])


def test_a_step_without_authorization_does_not_pause():
    ctx = _Ctx()
    plan = _plan("甲")
    plan["steps"] = [
        {
            "index": 1,
            "tool": "current_time",
            "purpose": "看时间",
            "stage": "s1",
            "needs_authorization": False,
            "status": "pending",
        }
    ]
    risk = risk_gate.inspect(ctx, _State(), "current_time", plan=plan)
    assert risk["risk"] == risk_gate.RISK_NONE


def test_request_approval_records_the_risk_and_redacts_typed_text():
    ctx = _Ctx()
    state = _State()
    risk = risk_gate.inspect(ctx, state, "computer.type")
    assert risk["risk"] == risk_gate.RISK_HIGH
    # 参数里带的是用户正在输入的内容，落库前必须脱敏。
    approval_id = risk_gate._redacted_arguments("computer.type", {"text": "我的密码"})
    assert approval_id["text"] != "我的密码"
    assert "字符" in approval_id["text"]
    assert risk_gate._redacted_arguments("shell.exec", {"cmd": "ls"}) == {"cmd": "ls"}
