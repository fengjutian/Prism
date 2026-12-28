"""造一个「带着可接管断点」的运行。

断点的结构必须由产品代码自己写出来（`task_recovery.snapshot` 的
`_safe_model_boundary` 标记），所以这里跑一次会中途失败的真实流，
把运行里的断点原样取出来，再把 run 摆回「运行中 + 有断点」——

这正是 worker 崩在模型边界上之后，库里该有的状态。

两个场景共用它：

* 崩溃一致性：另一个进程领取这个断点后被强杀，断点必须还能被接管。
* 并发领取：两个路径同时领取同一个断点，只能有一个成功。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.errors import AppError, ErrorCode
from app.core.request_context import run_id_var
from app.db.session import SessionLocal
from app.models.entities import Run
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    StreamDone,
    StreamEvent,
    TextDelta,
)


def capture_checkpoint(
    client: TestClient,
    conversation: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, list[Any], int]:
    """跑一次必然失败的流，返回 (run_id, checkpoint, checkpoint_iteration)。"""

    captured: list[tuple[str, list[Any], int]] = []

    class CrashingProvider(ModelProvider):
        async def stream(
            self,
            *,
            model: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            yield TextDelta(text="写了一半")
            run_id = run_id_var.get()
            assert run_id is not None
            with SessionLocal() as db:
                row = db.get(Run, run_id)
                assert row is not None
                checkpoint = row.checkpoint
                iteration = row.checkpoint_iteration
                assert checkpoint is not None and iteration is not None
                captured.append((run_id, checkpoint, iteration))
            raise ValueError("worker exited")

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", CrashingProvider)
    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": "开始"},
    ) as response:
        response.read()
    assert captured, "流没有跑到写断点的位置"
    return captured[0]


def capture_timeout_checkpoint(
    client: TestClient,
    conversation: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, list[Any], int]:
    """模型在一次安全断点之后超时，返回 (run_id, checkpoint, iteration)。"""

    captured: list[tuple[str, list[Any], int]] = []

    class TimedOutProvider(ModelProvider):
        async def stream(
            self,
            *,
            model: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            yield TextDelta(text="写了一半")
            run_id = run_id_var.get()
            assert run_id is not None
            with SessionLocal() as db:
                row = db.get(Run, run_id)
                assert row is not None
                checkpoint = row.checkpoint
                iteration = row.checkpoint_iteration
                assert checkpoint is not None and iteration is not None
                captured.append((run_id, checkpoint, iteration))
            raise AppError(ErrorCode.MODEL_TIMEOUT, "模型响应超时")

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", TimedOutProvider)
    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": "开始"},
    ) as response:
        response.read()
    assert captured, "流没有跑到写断点的位置"
    return captured[0]


def install_recovery_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """把模型换成「一句话就答完」的桩。

    恢复流程要验的是「断点能不能被接管、run 能不能跑完」，
    不是模型答得好不好——用会抛异常的 provider 会把恢复路径本身盖掉。
    """

    class RecoveryProvider(ModelProvider):
        async def stream(
            self,
            *,
            model: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            yield TextDelta(text="恢复后的正文")
            yield StreamDone(reply=ModelReply(text="恢复后的正文"))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", RecoveryProvider)


def restore_running(run_id: str, checkpoint: list[Any], iteration: int) -> None:
    """把失败的 run 摆回「运行中 + 有断点」。

    失败收尾会清掉断点（`finalize_failure` 见到安全边界标记就清），
    而崩溃之后库里留下的正是「还标着在跑、但 worker 已经没了」的状态。
    """

    with SessionLocal() as db:
        row = db.get(Run, run_id)
        assert row is not None
        row.status = "running"
        row.finished_at = None
        row.checkpoint = checkpoint
        row.checkpoint_iteration = iteration
        db.commit()
