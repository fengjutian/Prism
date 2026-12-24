"""Bounded histories of approved desktop tasks. No commands or PIDs from callers."""

from __future__ import annotations

import subprocess
import threading
from contextlib import suppress
from dataclasses import dataclass

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace import desktop_shell
from app.services.tooling.workspace.dev_service import Service

OPERATIONS = ("build", "test", "typecheck", "lint")
_lock = threading.Lock()


@dataclass
class Task:
    operation: str
    runner: Service

    def status(self) -> dict:
        code = self.runner.process.poll()
        if code is None:
            state = "running"
        elif self.runner.cancelled:
            state = "cancelled"
        elif code == 124:
            state = "timeout"
        else:
            state = "succeeded" if code == 0 else "failed"
        return {"task_id": self.runner.id, "task": self.operation, "state": state, "exit_code": code}


_history: dict[str, list[Task]] = {}


def manage(owner: str, grant: str, name: str, args: dict, snapshot: dict | None) -> dict:
    with _lock:
        history = _history.get(owner, [])
        if name == "shell.task.start":
            if not snapshot or snapshot.get("grant") != grant or args["task"] not in OPERATIONS:
                raise desktop_shell.changed()
            running = [item for item in history if item.runner.process.poll() is None]
            if len(running) >= 2:
                raise AppError(
                    ErrorCode.TOOL_EXECUTION_FAILED,
                    "当前 Agent 已有两个后台任务运行，请等待或取消任务。",
                    status_code=409,
                )
            if len(history) >= 10:
                history.remove(next(item for item in history if item not in running))
            runner = Service(grant, 0, snapshot, timeout_ms=snapshot["timeout_ms"])
            created = Task(args["task"], runner)
            history.append(created)
            _history[owner] = history
            return created.status()
        visible = [item for item in reversed(history) if item.runner.grant == grant]
        if name == "shell.task.list":
            return {"tasks": [item.status() for item in visible]}
        task: Task | None = next((item for item in visible if item.runner.id == args["task_id"]), None)
        if not task:
            raise AppError(ErrorCode.POLICY_DENIED, "当前项目没有此后台任务。", status_code=403)
    if name == "shell.task.wait":
        with suppress(subprocess.TimeoutExpired):
            task.runner.process.wait(timeout=5)
    elif name == "shell.task.cancel":
        task.runner.stop()
    elif name == "shell.task.output":
        return {**task.status(), **task.runner.output()}
    return task.status()
