"""循环的错误契约。

循环本身只认识这几种「不该被吞掉」的中断；
平台侧的审批、取消等语义都由适配器翻译。
"""

from __future__ import annotations


class HarnessError(Exception):
    """harness 的基类错误。"""


class ToolApprovalInterrupt(HarnessError):
    """工具需要人工审批：循环必须**挂起**，而不是当作失败。

    带着现场信息抛给上层，由上层决定检查点怎么存、审批 id 怎么发。
    循环不会把它翻译成工具结果——因为这一步工具根本没跑。
    """

    def __init__(self, *, turn: int, tool_name: str, payload: BaseException | None = None) -> None:
        self.turn = turn
        self.tool_name = tool_name
        # 平台自用：审批 id 之类的上下文，循环不解释。
        self.payload = payload
        super().__init__(f"tool {tool_name} requires approval at turn {turn}")
