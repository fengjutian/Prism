"""Cooperative pause for a live chat run. A paused task keeps its loop state in the worker."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from weakref import WeakKeyDictionary


@dataclass
class Pause:
    released: asyncio.Event = field(default_factory=asyncio.Event)
    waiting: bool = False


_pauses: WeakKeyDictionary[asyncio.Task, Pause] = WeakKeyDictionary()


def pause_state(task: asyncio.Task) -> str:
    gate = _pauses.get(task)
    if gate is None:
        return "running"
    return "paused" if gate.waiting else "pausing"


def set_paused(task: asyncio.Task, paused: bool) -> str:
    if paused:
        _pauses.setdefault(task, Pause())
    elif gate := _pauses.pop(task, None):
        gate.released.set()
    return pause_state(task)


async def pause_boundary(db, state, turn: int, boundary: str) -> None:
    from app.services.execution.run_stream import get_run_hub

    channel = get_run_hub().get(state.run_id)
    if not channel or not channel.task:
        return
    while gate := _pauses.get(channel.task):
        gate.waiting = True
        if state.run.checkpoint:
            first, *rest = state.run.checkpoint
            state.run.checkpoint = [{**first, "_user_paused": True}, *rest]
        state.recorder.event("run.paused", iteration=turn, boundary=boundary)
        # Never hold an open transaction while waiting for the user.
        db.commit()
        await gate.released.wait()
        state.recorder.event("run.resumed", iteration=turn, boundary=boundary)
        db.commit()
