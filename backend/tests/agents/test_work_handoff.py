import asyncio
from dataclasses import dataclass
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, MagicMock, Mock

from app.services.agents.collaboration import subagents
from app.services.agents.planning.work_handoff import (
    capture,
    diagnose,
    evidence_notice,
    handoff,
    observe_result,
    unsupported,
    visual_check,
)
from app.services.agents.runtime.chat_control import Steering, accept_steering, pending


def test_evidence_notice_preserves_full_report_and_pending_steps():
    text = "已完成页面实现。\n\n## 交付文件\n- index.html\n- README.md"
    pending = "视觉校验" + "移动端和桌面端" * 30 + "，无法启动服务"
    todos = [{"content": "实现页面", "status": "completed"}, {"content": pending, "status": "pending"}]
    work = Obj(open_steps=1, failed_checks=set())
    notice = evidence_notice(text, {"remaining": [pending[:160]]}, work, {"report_todos": todos})
    assert "1/2" in notice and pending in notice
    assert notice.startswith("**未能确认任务完成**") and notice.endswith(text)


def test_evidence_notice_excludes_command_arguments_and_stale_plan():
    work = Obj(open_steps=0, failed_checks={"check"})
    delivery = {"failed_command": {"args": "SECRET"}, "visual": {"name": "workspace.compare_layout"}}
    notice = evidence_notice("测试全部通过", delivery, work, {"report_todos": [{"content": "旧任务"}]})
    assert "SECRET" not in notice and "旧任务" not in notice
    assert "命令执行失败" in notice and "页面对比未通过" in notice and "缺少可确认测试" in notice


def test_evidence_and_diagnosis():
    assert diagnose({"stderr": 'File "/private/project/main.py", line 92\nTypeError: x'}) == ("type", "main.py:92")
    assert diagnose({"stdout": "src/main.ts:73:2 error TS1001"}) == ("syntax", "main.ts:73")
    work = Obj(outstanding=False)
    assert unsupported("测试全部通过", {}, work, {})
    d = {"writes": 0}
    recorder = Mock()
    call = Obj(name="shell.exec", arguments={"command": "pytest"})
    for n in range(2):
        observe_result(d, call, {"exit_code": 1, "stderr": "AssertionError"}, True, recorder, n)
    assert d["root"]["count"] == 2
    d["writes"] = 1
    observe_result(d, Obj(name="shell.exec", arguments={"command": "echo"}), {"exit_code": 0}, False, recorder, 3)
    assert unsupported("已修复", d, work, {})
    observe_result(d, call, {"exit_code": 0}, False, recorder, 4)
    assert not unsupported("已修复", d, work, {})


def test_visual_bounded():
    d = {"restricted": False, "writes": 0}
    call = Obj(name="workspace.compare_layout", arguments={"path": "index.html"})
    for n in range(3):
        observe_result(d, call, {"matched": False}, True, Mock(), n)
        assert not visual_check(d, [call.name])
        d["writes"] += 1
        assert bool(visual_check(d, [call.name])) == (n < 2)


def test_history_handoff_and_steer():
    @dataclass(frozen=True)
    class Agent:
        model: str

    d = {"remaining": ["fix"], "criteria": ["old"]}
    ctx = Obj(data={"delivery": d}, turn=2, append=Mock())
    state = Obj(
        messages=[{"role": "user", "content": x} for x in ("prior", "request")],
        agent=Agent("a"),
        run=Obj(model="a"),
        user_message=Obj(content="request"),
        user_content="request",
        run_id="rid",
        recorder=Mock(),
    )
    capture(state, ctx)
    messages = handoff(ctx, state, state.messages[-1:])
    assert "prior" in messages[-1]["content"] and "fix" in messages[-1]["content"]
    pending["rid"] = Steering("new goal", Mock(), "b", True)
    accept_steering(ctx, state)
    assert state.agent.model == state.run.model == "b"
    assert "criteria" not in d and not d["remaining"] and d["goal"] == "new goal"


def test_recover_only_before_start(monkeypatch):
    db = MagicMock()
    db.get.return_value = None
    slot = MagicMock()
    slot.__aenter__ = AsyncMock(side_effect=[TimeoutError(), None, None])
    monkeypatch.setattr(subagents, "DistributedSlot", Mock(return_value=slot))
    monkeypatch.setattr(subagents, "SessionLocal", MagicMock())
    child = AsyncMock(side_effect=[{"text": "ok"}, TimeoutError()])
    monkeypatch.setattr(subagents, "run_subagent", child)
    result = asyncio.run(
        subagents.run_subagent_batch(
            db,
            arguments={
                "tasks": [{"agent_id": "a", "task": str(i), "max_expert_runs": 1} for i in range(2)],
                "max_concurrency": 1,
            },
            parent_run_id="parent",
        )
    )
    assert child.await_count == 2
    assert result["results"][0]["retried_before_dispatch"]
    assert result["results"][1]["error_code"] == "subagent_timeout"
