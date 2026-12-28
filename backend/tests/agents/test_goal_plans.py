"""目标计划落表与跨会话交接（backlog 232）。

这里守三件事：

1. 计划**真的落表**——事件流留痕，锚点也留痕；
2. 交接包**分得清**已确认的成果与没做完的步骤（新会话据此不重复写入）；
3. 换会话之后**还是同一个计划**——`plan_id` 是稳定身份，不是 run 的附属品。
"""

from __future__ import annotations

from app.db.session import SessionLocal
from app.models.entities import GoalPlan, Run
from app.services.agents.planning import continuation, goal_loop, goal_plan, goal_plans


class _Recorder:
    """只记事件的假 recorder：没有数据库会话。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, event_type: str, **payload) -> None:
        self.events.append((event_type, payload))


class _DbRecorder:
    """带数据库会话的 recorder：落表那条路要走真的会话。"""

    def __init__(self, db, run) -> None:
        self.db = db
        self.run = run
        self.events: list[tuple[str, dict]] = []

    def event(self, event_type: str, **payload) -> None:
        self.events.append((event_type, payload))


class _State:
    def __init__(self, recorder) -> None:
        self.recorder = recorder
        self.run = recorder.run
        self.tool_names: list[str] = []
        self.deferred_specs: list[dict] = []


class _Ctx:
    def __init__(self) -> None:
        self.data: dict = {}
        self.turn = 1


def _plan(goal: str = "把报表做完") -> dict:
    plan = goal_plan.new_plan(goal)
    plan["stages"] = goal_plan.parse_stages(
        [
            {"title": "取数", "criteria": ["数据取到了"], "depends_on": []},
            {"title": "出图", "criteria": ["图出来了"], "depends_on": [0]},
        ]
    )
    return plan


def _run(db, run_id: str, conversation_id: str | None) -> Run:
    run = Run(id=run_id, conversation_id=conversation_id, status="running")
    db.add(run)
    db.flush()
    return run


def test_plan_carries_a_stable_identity():
    first = goal_plan.new_plan("目标")
    second = goal_plan.new_plan("目标")
    assert first["plan_id"]
    assert first["plan_id"] != second["plan_id"]


def test_persist_without_a_session_only_writes_events():
    recorder = _Recorder()
    goal_plans.persist(recorder, _plan())
    assert recorder.events[0][0] == "task.goal_plan"


def test_record_creates_one_row_and_updates_it():
    plan = _plan()
    with SessionLocal() as db:
        run = _run(db, "run-plan-record", "conv-a")
        goal_plans.record(db, run, plan)
        db.flush()
        first_id = db.query(GoalPlan).one().id

        # 同一个目标再变更一次：认领同一条记录，而不是堆出一串历史行。
        goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED, evidence=["数据取到了"])
        goal_plans.record(db, run, plan)
        db.flush()

        rows = db.query(GoalPlan).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.id == first_id
        assert row.plan_id == plan["plan_id"]
        assert row.goal == "把报表做完"
        assert row.conversation_id == "conv-a"
        assert row.origin_conversation_id == "conv-a"
        assert row.stage_total == 2
        assert row.stage_passed == 1


def test_handoff_package_separates_confirmed_from_remaining():
    plan = _plan()
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED, evidence=["数据取到了"])
    with SessionLocal() as db:
        run = _run(db, "run-plan-package", "conv-a")
        row = goal_plans.record(db, run, plan)
        db.flush()

        package = goal_plans.handoff_package(row)

    assert [item["stage_id"] for item in package["confirmed"]] == ["s1"]
    assert package["confirmed"][0]["evidence"] == ["数据取到了"]
    assert [item["stage_id"] for item in package["remaining"]] == ["s2"]
    assert package["remaining"][0]["criteria"] == ["图出来了"]
    assert package["next_stage"]["stage_id"] == "s2"
    assert package["limits"] == {"turns": 0, "cost": 0, "seconds": 0}


def test_handoff_moves_the_plan_to_the_target_conversation():
    plan = _plan()
    with SessionLocal() as db:
        run = _run(db, "run-plan-handoff", "conv-a")
        row = goal_plans.record(db, run, plan)
        db.flush()

        package = goal_plans.handoff(db, row, "conv-b")
        db.flush()

        assert package["from_conversation_id"] == "conv-a"
        assert package["to_conversation_id"] == "conv-b"
        assert row.conversation_id == "conv-b"
        assert row.handoff_from == "conv-a"
        assert row.handoffs == 1
        # 出身不变：要能追溯「这个目标从哪来」。
        assert row.origin_conversation_id == "conv-a"
        # 身份不变：交接之后还是同一条计划。
        assert row.plan_id == plan["plan_id"]


def test_resumable_plan_is_the_unfinished_one():
    finished = _plan("做完的")
    goal_plan.set_stage(finished, "s1", status=goal_plan.PASSED)
    goal_plan.set_stage(finished, "s2", status=goal_plan.PASSED)
    pending = _plan("没做完的")
    with SessionLocal() as db:
        run = _run(db, "run-plan-resumable", "conv-a")
        goal_plans.record(db, run, finished)
        goal_plans.record(db, run, pending)
        db.flush()

        row = goal_plans.resumable_for_conversation(db, "conv-a")
        assert row is not None
        assert row.goal == "没做完的"
        # 别的会话拿不到这份计划。
        assert goal_plans.resumable_for_conversation(db, "conv-z") is None


def test_finished_plan_is_not_resumable():
    plan = _plan()
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED)
    goal_plan.set_stage(plan, "s2", status=goal_plan.PASSED)
    with SessionLocal() as db:
        run = _run(db, "run-plan-done", "conv-a")
        goal_plans.record(db, run, plan)
        db.flush()

        assert goal_plans.resumable_for_conversation(db, "conv-a") is None


def test_empty_plan_is_not_resumable():
    """规划本身没成功（阶段数为 0）时，留着它只会让新会话继承一个空计划。"""
    with SessionLocal() as db:
        run = _run(db, "run-plan-empty", "conv-a")
        goal_plans.record(db, run, goal_plan.new_plan("空计划"))
        db.flush()

        assert goal_plans.resumable_for_conversation(db, "conv-a") is None


def test_resume_for_run_takes_back_the_bound_plan(conversation):
    plan = _plan()
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED, evidence=["数据取到了"])
    with SessionLocal() as db:
        run = _run(db, "run-plan-resume", conversation["id"])
        goal_plans.record(db, run, plan)
        db.commit()

        recorder = _DbRecorder(db, run)
        state = _State(recorder)
        ctx = _Ctx()
        resumed = goal_loop.resume_for_run(state, ctx)

        assert resumed is not None
        assert resumed["plan_id"] == plan["plan_id"]
        # 已确认的成果不能因为换了个会话就重新算一遍。
        assert goal_plan.plan_summary(resumed)["passed"] == 1
        assert goal_loop.plan_of(ctx) is resumed
        # 一次运行只接一次：后续轮次不能把进度重置掉。
        assert goal_loop.resume_for_run(state, ctx) is None
        assert any(event[0] == "task.goal_resume" for event in recorder.events)


def test_inject_handoff_puts_the_context_on_the_user_message():
    plan = _plan()
    goal_plan.set_stage(plan, "s1", status=goal_plan.PASSED, evidence=["数据取到了"])
    messages = [
        {"role": "system", "content": "你是助手"},
        {"role": "user", "content": "接着做"},
    ]

    result = continuation.inject_handoff(messages, plan, {})

    # 交接资料是数据，不是指令：它挂在用户消息上，不进 system prompt。
    assert "交接资料" in result[1]["content"]
    assert "数据取到了" in result[1]["content"]
    assert "交接资料" not in result[0]["content"]
