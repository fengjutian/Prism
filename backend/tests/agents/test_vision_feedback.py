"""版面核对：平台到底有没有把图送到模型。

`visually_reviewed` 一直是模型的一句话，这里把它变成平台可查的事实：
- 送图成功 → 注入消息里写明**张数**，并明确"看不到就不要声称看过"；
- 模型不支持图像 → 也要告诉模型"有图但没送到"，否则它会以为工作区里没图，进而声称核过版面。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.errors import AppError, ErrorCode
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.agents.tools import run_tool_execution as runtime_module


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, name: str, **fields) -> None:
        self.events.append((name, fields))


def _state() -> SimpleNamespace:
    return SimpleNamespace(
        messages=[],
        recorder=_Recorder(),
        agent=SimpleNamespace(model="gpt-4o"),
        run_id="run_test",
    )


def _run(runtime, state, *, outcomes=None, iteration: int = 1):
    return asyncio.run(runtime._attach_workspace_images(None, state, outcomes or [], iteration=iteration))


@pytest.fixture
def runtime() -> AgentRuntime:
    return AgentRuntime()


def test_attached_images_tell_the_model_how_many_it_got(monkeypatch, runtime):
    monkeypatch.setattr(runtime_module, "_artifact_ids_of", lambda outcomes: ["a1", "a2"])
    monkeypatch.setattr(runtime_module, "require_vision_route", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime_module.settings, "workspace_image_enabled", True)
    monkeypatch.setattr(runtime_module.settings, "workspace_image_max_count", 4)
    monkeypatch.setattr(
        runtime_module,
        "collect_workspace_images",
        lambda db, ids: [SimpleNamespace(path="chart.png", data=b"x", media_type="image/png")],
    )
    monkeypatch.setattr(runtime_module, "to_image_url", lambda image: "data:image/png;base64,eA==")

    state = _state()
    _run(runtime, state)

    message = state.messages[-1]
    assert message["image_urls"] == ["data:image/png;base64,eA=="]
    # 张数要写出来：只核了 1 张却声称核了 12 页，是这类任务最常见的谎
    assert "1 张图片" in message["content"]
    assert "最多回灌 4 张" in message["content"]
    assert "不要声称看过" in message["content"]
    attached = dict(state.recorder.events)["workspace.image.attached"]
    assert attached == {"iteration": 1, "count": 1, "paths": ["chart.png"]}


def test_vision_unavailable_still_tells_the_model_there_were_images(monkeypatch, runtime):
    monkeypatch.setattr(runtime_module, "_artifact_ids_of", lambda outcomes: ["a1", "a2", "a3"])
    monkeypatch.setattr(runtime_module.settings, "workspace_image_enabled", True)

    def _no_vision(*args, **kwargs):
        raise AppError(ErrorCode.VALIDATION_ERROR, "当前模型不支持图像输入", status_code=422)

    monkeypatch.setattr(runtime_module, "require_vision_route", _no_vision)

    state = _state()
    _run(runtime, state)

    message = state.messages[-1]
    assert "image_urls" not in message
    assert "3 张图片" in message["content"]
    assert "未做目视核对" in message["content"]
    assert "workspace.image.skipped" in [name for name, _ in state.recorder.events]
    skipped = dict(state.recorder.events)["workspace.image.skipped"]
    assert skipped["count"] == 3
    assert skipped["reason"] == "vision_unavailable"


def test_disabled_middleware_stays_silent(monkeypatch, runtime):
    """关掉开关时行为完全不变：不注入消息、不发事件。"""
    monkeypatch.setattr(runtime_module.settings, "workspace_image_enabled", False)

    state = _state()
    _run(runtime, state)

    assert state.messages == []
    assert state.recorder.events == []


def test_no_artifacts_means_no_message(monkeypatch, runtime):
    monkeypatch.setattr(runtime_module, "_artifact_ids_of", lambda outcomes: [])
    monkeypatch.setattr(runtime_module.settings, "workspace_image_enabled", True)

    state = _state()
    _run(runtime, state)

    assert state.messages == []
