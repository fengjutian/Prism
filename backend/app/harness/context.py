"""一次运行的可变状态。

与平台无关：只有消息、工具声明、轮次和一个给上层用的 `data` 口袋
（计费、checkpoint、产物……都放这里，循环不解释）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .types import Message


@dataclass
class RunContext:
    run_id: str
    messages: list[Message] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    # 从检查点续跑时从 3 开始，新运行从 1 开始。
    start_turn: int = 1
    # 当前轮次（第一次 TurnStarted 时被赋值为 start_turn）。
    turn: int = 0
    # 流式前缀：模型输出过但没进 reply.text 的增量（有的 provider 只发 delta）。
    streamed: list[str] = field(default_factory=list)
    # 上层自用，循环不读。
    data: dict[str, Any] = field(default_factory=dict)

    def append(self, message: Message) -> None:
        self.messages.append(message)
