"""harness 的基础数据形状。

这里刻意**不**复用 `app.models` / `app.schemas` 的任何类型：
包内只认识「消息字典」「工具调用」「工具结果」三样东西，
平台侧用适配器把它们翻译成 ORM 与 DTO。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 消息就是 OpenAI 风格的 dict：{"role": ..., "content": ...}
# 不定义 Message 类，是因为它最终要原样发给模型；多一层包装只是多一次转换。
Message = dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    """模型提出的一次工具调用请求。"""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Reply:
    """一轮模型回复。

    只有 `text` 与 `tool_calls` 是循环真正需要的；其余字段是给上层
    （计费、报表、路由观察）透传的，循环本身不看。
    """

    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    provider_id: str = ""
    usage_source: str = ""


@dataclass(frozen=True)
class ToolOutcome:
    """一次工具调用的结局。

    `status` 是开放字符串（ok / denied / rejected / error ...），
    循环不解释它，只负责原样回灌给模型并转发给上层。
    """

    status: str
    result: Any = None
    error_code: str | None = None
    error_message: str | None = None
    # 平台自用的附载（产物 id、旁路文本、渲染器名……），循环不碰。
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RunResult:
    """一次运行的结果。`turns` 是最后一个执行过的轮次编号。"""

    answer: str
    turns: int
    tool_calls: int
