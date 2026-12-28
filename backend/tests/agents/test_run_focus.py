import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.core.errors import AppError
from app.services.agents.runtime import run_focus
from app.services.agents.runtime.task_assist import _bounded_events


def test_document_focus():
    tools = [{"function": {"name": name}} for name in ("visio.create", "workspace.trace_style")]
    kind = run_focus.document_kind("生成四泳道 Visio 文件")
    assert run_focus.focus_tools(tools, kind) == tools[:1]
    assert run_focus.document_kind("生成 Visio 和网页") is None
    assert run_focus.document_kind("生成 Word 和 Visio") is None
    data = {"delivery": {"verified_outputs": {"example.vsdx": "id"}}}
    assert run_focus.ready(data, kind)
    assert not run_focus.ready(data, "word")
    data["delivery"]["expected_outputs"] = ["missing.vsdx"]
    assert not run_focus.ready(data, kind)


def test_visio_guidance_separates_tool_limits_from_permissions():
    messages = [{"role": "system", "content": "base"}]
    tools = [{"function": {"name": "visio.create"}}]
    guided, offered = run_focus.review_focus({}, "visio", 1, messages, tools, None)
    assert "不能从工具缺失推断权限被拒" in guided[0]["content"]
    assert "线性草稿" in guided[0]["content"]
    assert offered == tools
    assert messages[0]["content"] == "base"
    assert run_focus.review_focus({}, "word", 1, messages, tools, None) == (messages, tools)


def test_visio_flow_guidance_prefers_structured_tool():
    messages = [{"role": "system", "content": "base"}]
    tools = [{"function": {"name": "visio.create_flow"}}]
    guided, offered = run_focus.review_focus({}, "visio", 1, messages, tools, None)
    assert "visio.create_flow" in guided[0]["content"]
    assert "手写 Open XML" in guided[0]["content"]
    assert offered == tools


def test_binary_and_stalled_review():
    call = SimpleNamespace(name="local_directory.read", arguments={"path": "folder/A.VSDX"})
    assert run_focus.blocked({}, call) == "binary_read"
    call.arguments["path"] = "a.txt"
    assert not run_focus.blocked({}, call)
    recorder = Mock()
    data = {"last_evidence_turn": 1}
    messages, tools = run_focus.review_focus(data, None, 5, [{"role": "system", "content": ""}], [1], recorder)
    assert tools is None and "重新评估" in messages[0]["content"]
    recorder.event.assert_called_once()


def test_no_delivery_removes_observation_tools_then_stops():
    tools = [
        {"function": {"name": name}}
        for name in ("local_directory.read", "local_directory.create", "visio.create")
    ]
    messages = [{"role": "system", "content": "base"}]
    data = {"last_output_turn": 1}
    recorder = Mock()
    guided, offered = run_focus.review_focus(data, "visio", 6, messages, tools, recorder)
    assert [spec["function"]["name"] for spec in offered] == ["local_directory.create", "visio.create"]
    assert "没有产出文件" in guided[0]["content"]
    recorder.event.assert_called_once_with("task.no_delivery", iteration=6, last_output=1, reviews=1)
    guided, offered = run_focus.review_focus(data, "visio", 7, guided, tools, recorder)
    assert offered
    guided, offered = run_focus.review_focus(data, "visio", 8, guided, tools, recorder)
    assert offered is None


def test_output_progress_resets_no_delivery_gate():
    data = {"last_output_turn": 1, "no_delivery_reviews": 2}
    call = SimpleNamespace(name="local_directory.create", arguments={"path": "out.vsdx", "text": "x"})
    outcome = SimpleNamespace(status="succeeded", error_code=None, result={"bytes_written": 1})
    run_focus.track(data, call, outcome, 6)
    assert data["last_output_turn"] == 6
    assert "no_delivery_reviews" not in data


def test_only_optional_readback_of_verified_output_can_be_skipped():
    data = {
        "document_kind": "visio",
        "artifact_paths": {"id": "out/a.vsdx"},
        "delivery": {"verified_outputs": {"a.vsdx": "id"}},
    }
    call = SimpleNamespace(name="local_directory.stat", arguments={"path": "out/a.vsdx"})
    assert run_focus.optional_check(data, call, "生成 Visio")
    assert not run_focus.optional_check(data, call, "生成 Visio 并验证文件")
    call.arguments["path"] = "input/a.vsdx"
    assert not run_focus.optional_check(data, call, "生成 Visio")
    call.arguments["path"] = "out/a.vsdx"
    data["unverified"] = True
    assert not run_focus.optional_check(data, call, "生成 Visio")


def test_timeout_closes_upstream():
    closed = []

    async def slow():
        try:
            await asyncio.sleep(10)
            yield None
        finally:
            closed.append(True)

    async def consume():
        with pytest.raises(AppError) as exc:
            await anext(_bounded_events(slow(), asyncio.get_running_loop().time() + 0.01))
        assert exc.value.details["turn_budget_exhausted"]
        assert closed

    asyncio.run(consume())
