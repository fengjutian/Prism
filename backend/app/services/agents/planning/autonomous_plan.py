"""自主规划：把模型给出的执行路径规范化成步骤序列，并认出哪些步骤需要额外授权。

用户只给目标，模型自己列出要用哪些工具、按什么顺序做。这份路径同样不可信：
步骤可能缺工具、工具名可能对不上当前可用清单、顺序可能超长。
这一层只做**纯数据规范化**，不执行工具、不申请授权、不改运行状态——
它只负责把「哪些步骤需要额外授权」标出来，暂停动作由上层决定。

几个刻意的取舍：

* **授权判定只有一个出口**。步骤上的 needs_authorization 标记是模型的显式声明，
  工具不在当前可用清单里是客观事实；两者都由 authorization_gaps 统一收口，
  parse_steps 不猜、不替上层下结论。
* **不修改传入的步骤**。调用方往往要把同一份步骤同时塞进提示词和事件记录，
  这里一律返回新对象。
* **提示词文本只留计划本身**。多一句指令就多一份被模型误读成命令的风险，
  唯一的例外是需要额外授权时的那句提醒。
"""

from __future__ import annotations

import json
from typing import Final, cast

#: 工具名上限
MAX_TOOL: Final = 120
#: 步骤目的上限
MAX_PURPOSE: Final = 200
#: 阶段 id 上限
MAX_STAGE: Final = 120
#: 步骤文本上限
MAX_RENDER: Final = 3000
#: 步骤状态
STEP_STATUSES: Final = ("pending", "done", "skipped")
#: 模型可能用来表达「这一步需要授权」的字段名
AUTHORIZATION_KEYS: Final = (
    "needs_authorization",
    "requires_authorization",
    "authorization_required",
    "needs_approval",
)
#: 需要额外授权时追加的提醒
AUTHORIZATION_NOTICE: Final = "部分步骤需要额外授权，未获授权前不要执行。"


def _as_text(value: object) -> str:
    """把任意值收敛成去掉首尾空白的字符串；非字符串返回空串。"""
    return value.strip() if isinstance(value, str) else ""


def _as_mapping(value: object) -> dict[str, object] | None:
    """把任意值收敛成字符串键的字典；不是字典返回 None。"""
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _as_list(value: object) -> list[object]:
    """把任意值收敛成列表；不是列表返回空列表。"""
    if isinstance(value, list):
        return cast("list[object]", value)
    return []


def _truthy(value: object) -> bool:
    """宽松地判断真假：布尔直接取值，字符串认常见写法，其余按类型判断。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1"}
    if isinstance(value, int | float):
        return bool(value)
    return False


def _step_status(mapping: dict[str, object]) -> str:
    """步骤状态；不认识的值归一到 pending。"""
    value = _as_text(mapping.get("status")).lower()
    return value if value in STEP_STATUSES else "pending"


def _needs_authorization(mapping: dict[str, object]) -> bool:
    """读取模型对授权的显式声明；没写就当没声明，判定交给 authorization_gaps。"""
    for key in AUTHORIZATION_KEYS:
        if key in mapping:
            return _truthy(mapping.get(key))
    return False


def _extract_items(payload: object) -> list[object]:
    """从字典 / 列表 / JSON 字符串里取出原始步骤项。"""
    data: object = payload
    if isinstance(data, str):
        text = data.strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return []
    mapping = _as_mapping(data)
    if mapping is not None:
        return _as_list(mapping.get("steps"))
    return _as_list(data)


def parse_steps(payload: object, *, max_steps: int = 24) -> list[dict[str, object]]:
    """把模型返回的执行路径规范化成步骤列表。

    payload 可以是 {"steps": [...]}、列表或 JSON 字符串；解析失败返回空列表。
    缺工具、工具不是字符串或全是空白的条目直接丢弃，其余字段按上限截断，
    超过 max_steps 的部分截断。
    """
    steps: list[dict[str, object]] = []
    for item in _extract_items(payload):
        mapping = _as_mapping(item)
        if mapping is None:
            continue
        tool = _as_text(mapping.get("tool"))[:MAX_TOOL]
        if not tool:
            continue
        if len(steps) >= max(0, max_steps):
            break
        steps.append(
            {
                "index": len(steps) + 1,
                "tool": tool,
                "purpose": _as_text(mapping.get("purpose"))[:MAX_PURPOSE],
                "stage": _as_text(mapping.get("stage"))[:MAX_STAGE],
                "needs_authorization": _needs_authorization(mapping),
                "status": _step_status(mapping),
            }
        )
    return steps


def authorization_gaps(steps: list[dict[str, object]], available: list[str]) -> list[dict[str, object]]:
    """挑出需要额外授权的步骤：模型标记过的，或工具不在当前可用清单里的。

    不修改传入的 steps。
    """
    allowed = set(available)
    gaps: list[dict[str, object]] = []
    for position, step in enumerate(steps, 1):
        mapping = _as_mapping(step)
        if mapping is None:
            continue
        tool = _as_text(mapping.get("tool"))
        flagged = _truthy(mapping.get("needs_authorization"))
        if not flagged and tool in allowed:
            continue
        gaps.append(
            {
                "index": _index_of(mapping, position),
                "tool": tool,
                "reason": "flagged" if flagged else "unavailable",
            }
        )
    return gaps


def _index_of(mapping: dict[str, object], position: int) -> int:
    """步骤自身的 index 优先；没有就用它在列表里的位置。"""
    raw = mapping.get("index")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    return position


def _cut(body: str, budget: int) -> str:
    """在预算内截断文本，尽量断在行边界上。"""
    if budget <= 0:
        return ""
    cut = body[:budget]
    newline = cut.rfind("\n")
    if newline > 0:
        return cut[:newline].rstrip()
    return cut.rstrip()


def render_steps(steps: list[dict[str, object]], *, current: str = "") -> str:
    """生成注入提示词的计划文本。

    每行是「序号. 工具名 —— 目的」，current 指到的步骤会标出「（当前进行中）」；
    只要有步骤需要额外授权，末尾就追加一句提醒。
    """
    lines: list[str] = []
    flagged = False
    for position, step in enumerate(steps, 1):
        mapping = _as_mapping(step)
        if mapping is None:
            continue
        tool = _as_text(mapping.get("tool"))
        purpose = _as_text(mapping.get("purpose"))
        index = _index_of(mapping, position)
        line = f"{index}. {tool}"
        if purpose:
            line += f" —— {purpose}"
        if current and (tool == current or str(index) == current):
            line += "（当前进行中）"
        lines.append(line)
        flagged = flagged or _truthy(mapping.get("needs_authorization"))
    notice = AUTHORIZATION_NOTICE if flagged else ""
    budget = MAX_RENDER - (len(notice) + 1 if notice else 0)
    body = "\n".join(lines)
    if len(body) > budget:
        body = _cut(body, budget)
    if notice:
        return f"{body}\n{notice}" if body else notice
    return body


def plan_digest(steps: list[dict[str, object]]) -> dict[str, int]:
    """步骤序列的计数摘要（skipped 只计入 total，不算 done 也不算 pending）。"""
    total = done = pending = needs = 0
    for step in steps:
        mapping = _as_mapping(step)
        if mapping is None:
            continue
        total += 1
        status = _step_status(mapping)
        if status == "done":
            done += 1
        elif status == "pending":
            pending += 1
        if _truthy(mapping.get("needs_authorization")):
            needs += 1
    return {
        "total": total,
        "done": done,
        "pending": pending,
        "needs_authorization": needs,
    }
