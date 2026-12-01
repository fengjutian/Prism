"""上下文窗口管理。

V0.1 之前把整个会话历史原样发给模型：历史一长就会超出模型窗口导致 400，
而且成本随轮次线性增长。这里按字符预算从**最新消息往回**装载，超出的旧消息丢弃。

为什么用字符而不是 token：避免引入 tiktoken 这类与具体模型绑定的依赖。
字符预算是保守的近似，跨 provider/model 都可控；后续接真实计费时再换成
按模型 tokenizer 计费。
"""

from __future__ import annotations

import json
<<<<<<< HEAD
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
=======
from collections.abc import Sequence
from dataclasses import dataclass, field
>>>>>>> c9ed2c609a314b6f9dd6feeb717e45ccfb1952e9
from typing import Any

# 每条消息的 role/分隔符等结构开销（保守估计）。
_PER_MESSAGE_OVERHEAD = 8


def context_breakdown(
    messages: Sequence[dict[str, Any]], tool_specs: Sequence[dict[str, Any]]
) -> dict[str, int]:
    """Count input characters by segment without retaining the input itself."""
    counts = dict.fromkeys(
        ("system", "conversation", "tool_calls", "tool_results", "tool_definitions"), 0
    )
    roles = {"system": "system", "tool": "tool_results"}
    for message in messages:
        segment = roles.get(message.get("role"), "conversation")
        counts[segment] += len(message.get("content") or "")
        if calls := message.get("tool_calls"):
            counts["tool_calls"] += len(json.dumps(calls, ensure_ascii=False, separators=(",", ":")))
    if tool_specs:
        counts["tool_definitions"] = len(
            json.dumps(tool_specs, ensure_ascii=False, separators=(",", ":"))
        )
    return {**counts, "total_chars": sum(counts.values())}


def measure_used_chars(messages: Sequence[dict[str, Any]]) -> int:
    """消息部分真正占用的字符数——与 `build_messages` 的预算口径一致。

    预算口径 = 内容字符 + 每条非 system 消息 8 字符的结构开销估算。
    `context_breakdown` 的 `total_chars` **不含**这层开销（那是有意的：
    分解视图要的是「谁吃掉了多少」），所以两者不能直接互相比较——
    拿预算做判断时用这个函数。

    工具调用消息的 `tool_calls` 参数文本也算进去：这类消息的 `content`
    通常是空的，只量 content 会把它们当成零成本消息。
    """
    system_chars, history_chars, tool_chars = measure_messages(messages)
    return system_chars + history_chars + tool_chars + measure_overhead(messages)


# ---------------------------------------------------------------------------
# 占用分解：预算被谁吃掉了
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContextBreakdown:
    """一次模型请求前，预算被谁吃掉了。

    光看「用了多少字符」没法回答「为什么历史被丢了」——所以把占用拆开：

    - `system_chars`：system 消息的实测字符数，它的构成是
      `agent_prompt_chars` + `skills_chars` + `mode_hint_chars` +
      `memory_chars` + `summary_chars`（外加少量分隔符）；
    - `history_chars`：保留下来的对话历史；
    - `tool_result_chars`：**工具循环里累积的工具结果**；
    - `overhead_chars`：每条消息的固定结构开销估算；
    - `tool_spec_chars`：工具定义（JSON Schema）。

    最后两项是重点：

    1. 工具结果不来自历史装载，所以 `CONTEXT_MAX_CHARS` 原本管不到它。
       累积起来能把实际请求撑到预算之外——不量出来就看不见。
    2. 工具定义根本不在消息里，但每次请求都随 body 发给模型，
       占的是模型的输入窗口，却从来不受字符预算约束。
    """

    budget_chars: int
    used_chars: int
    system_chars: int
    agent_prompt_chars: int
    skills_chars: int
    mode_hint_chars: int
    memory_chars: int
    summary_chars: int
    history_chars: int
    tool_result_chars: int
    overhead_chars: int
    tool_spec_chars: int
    kept_messages: int
    dropped_messages: int
    truncated_newest: bool
    # system 的五个分项是否可还原。从检查点续跑时拿不到原始拼装过程，
    # 此时 system_chars 仍量得出来，但分项留 0 并把这个标志置 False。
    system_parts_known: bool

    @property
    def over_budget(self) -> bool:
        """消息部分是否超出了声明的预算。"""
        return self.used_chars > self.budget_chars

    @property
    def request_chars(self) -> int:
        """一次请求真正带走的字符数（消息 + 工具定义）。"""
        return self.used_chars + self.tool_spec_chars

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["over_budget"] = self.over_budget
        data["request_chars"] = self.request_chars
        return data


def _role_of(message: Mapping[str, object] | ChatMessage) -> object:
    if isinstance(message, ChatMessage):
        return message.role
    return message.get("role")


def _tool_call_args_chars(tool_calls: object) -> int:
    """assistant 消息里 tool_calls 的参数文本也算进占用。

    这类消息的 `content` 通常是空的（模型只发了工具调用），
    只量 content 会把它们当成零成本消息。
    """
    if not isinstance(tool_calls, Sequence) or isinstance(tool_calls, str | bytes):
        return 0
    total = 0
    for call in tool_calls:
        if not isinstance(call, Mapping):
            continue
        function = call.get("function")
        if not isinstance(function, Mapping):
            continue
        total += len(str(function.get("name") or ""))
        total += len(str(function.get("arguments") or ""))
    return total


def measure_messages(
    messages: Sequence[Mapping[str, object] | ChatMessage],
) -> tuple[int, int, int]:
    """按角色把已经发给模型的消息量一遍。

    返回 (system 字符数, 对话历史字符数, 工具结果字符数)。
    只算内容——每条消息的 role/分隔符开销按固定值估计即可，
    这里要的是**分解**而不是精确到个位数的总数。

    消息可以是 `ChatMessage`（历史装载的结果）也可以是 dict（工具循环里
    追加的消息），两种都收。
    """
    system_chars = 0
    history_chars = 0
    tool_chars = 0
    for message in messages:
        if isinstance(message, ChatMessage):
            role: object = message.role
            content = message.content
            extra = 0
        else:
            role = message.get("role")
            content = str(message.get("content") or "")
            extra = _tool_call_args_chars(message.get("tool_calls"))
        size = len(content) + extra
        if role == "system":
            system_chars += size
        elif role == "tool":
            tool_chars += size
        else:
            history_chars += size
    return system_chars, history_chars, tool_chars


def measure_overhead(messages: Sequence[Mapping[str, object] | ChatMessage]) -> int:
    """每条**非 system** 消息的固定结构开销。

    与 `build_messages` 的口径对齐：它把预算扣掉 system 提示之后，
    才给每条历史消息算 8 字符开销——system 那条自己没被算钱。
    对齐之后，「刚装载完的上下文必然不超预算」才是精确成立的事实，
    而不是「差不多不超」。
    """
    non_system = sum(1 for message in messages if _role_of(message) != "system")
    return non_system * _PER_MESSAGE_OVERHEAD


def measure_tool_specs(specs: Sequence[Mapping[str, object]]) -> int:
    """工具定义（JSON Schema）的字符数。

    工具定义**不在消息里**，但每次请求都随 body 一起发给模型——
    它占的是模型的输入窗口，却从来不受 `CONTEXT_MAX_CHARS` 约束。
    """
    total = 0
    for spec in specs:
        total += len(json.dumps(spec, ensure_ascii=False))
    return total


def build_breakdown(
    *,
    budget_chars: int,
    messages: Sequence[Mapping[str, object] | ChatMessage],
    parts: Mapping[str, int],
    tool_spec_chars: int = 0,
    dropped_messages: int = 0,
    truncated_newest: bool = False,
) -> ContextBreakdown:
    """把「预算被谁吃掉了」算出来。

    `parts` 是 system 部分的构成（agent / skills / mode / memory / summary）。
    `parts` 为空表示这份构成**不可还原**（例如从检查点续跑），
    此时 `system_parts_known` 为 False，五个分项留 0，但 `system_chars`
    仍然照实量出来。

    `used_chars` 含每条非 system 消息的固定开销估算，与 `build_messages` 的口径一致，
    所以可以直接和 `budget_chars` 比：刚装载完的上下文必然不超预算。
    """
    system_chars, history_chars, tool_chars = measure_messages(messages)
    overhead_chars = measure_overhead(messages)
    return ContextBreakdown(
        budget_chars=budget_chars,
        used_chars=system_chars + history_chars + tool_chars + overhead_chars,
        system_chars=system_chars,
        agent_prompt_chars=parts.get("agent", 0),
        skills_chars=parts.get("skills", 0),
        mode_hint_chars=parts.get("mode", 0),
        memory_chars=parts.get("memory", 0),
        summary_chars=parts.get("summary", 0),
        history_chars=history_chars,
        tool_result_chars=tool_chars,
        overhead_chars=overhead_chars,
        tool_spec_chars=tool_spec_chars,
        kept_messages=len(messages),
        dropped_messages=dropped_messages,
        truncated_newest=truncated_newest,
        system_parts_known=bool(parts),
    )


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True)
class ContextResult:
    messages: list[ChatMessage] = field(default_factory=list)
    dropped_messages: int = 0
    used_chars: int = 0
    truncated_newest: bool = False


def build_messages(
    system_prompt: str,
    history: Sequence[ChatMessage],
    max_chars: int,
    *,
    summary: str | None = None,
) -> ContextResult:
    """在 max_chars 字符预算内构造 [system, ...history] 消息列表。

    - system prompt 永远保留（预算不足时退化为截断它，而不是丢弃）。
    - 历史从最新往回装；装不下的旧消息整条丢弃。
    - 若最新一条本身就超预算，对其内容做尾部截断，保证请求至少带上当前输入。
    """
    max_chars = max(1, max_chars)
    if summary:
        # 摘要放在系统提示之后：它代表"更早的对话"，语义上属于背景而不是用户发言
        system_prompt = f"{system_prompt}\n\n[早前对话摘要]\n{summary}"
    budget = max_chars - len(system_prompt)

    if budget <= 0:
        return ContextResult(
            messages=[ChatMessage(role="system", content=system_prompt[-max_chars:])],
            dropped_messages=len(history),
            used_chars=max_chars,
            truncated_newest=True,
        )

    selected: list[ChatMessage] = []
    used = 0
    truncated_newest = False

    for message in reversed(history):
        cost = len(message.content) + _PER_MESSAGE_OVERHEAD
        if used + cost <= budget:
            selected.append(message)
            used += cost
            continue

        if not selected:
            room = budget - _PER_MESSAGE_OVERHEAD
            if room > 0:
                selected.append(ChatMessage(role=message.role, content=message.content[-room:]))
                used = budget
                truncated_newest = True
        break

    selected.reverse()
    return ContextResult(
        messages=[ChatMessage(role="system", content=system_prompt), *selected],
        dropped_messages=len(history) - len(selected),
        used_chars=len(system_prompt) + used,
        truncated_newest=truncated_newest,
    )


# ---------------------------------------------------------------------------
# 裁剪：把超出预算的消息裁回去
# ---------------------------------------------------------------------------

_TOOL_RESULT_OMITTED_HINT = "结果因超出上下文预算被省略"


@dataclass(frozen=True)
class TrimOutcome:
    """一次裁剪的结果。

    `messages` 是裁剪后的**新列表**——调用方的原列表不动。
    `still_over_budget=True` 表示裁到底了仍然超预算（如实说，不假装压进去了）。
    """

    messages: list[dict[str, Any]]
    used_chars: int
    dropped_tool_groups: int = 0
    truncated_tool_results: int = 0
    dropped_history_messages: int = 0
    saved_chars: int = 0
    still_over_budget: bool = False

    @property
    def changed(self) -> bool:
        return bool(
            self.dropped_tool_groups
            or self.truncated_tool_results
            or self.dropped_history_messages
        )


def _is_tool_call_message(message: dict[str, Any]) -> bool:
    return message.get("role") == "assistant" and bool(message.get("tool_calls"))


def _tool_groups(messages: Sequence[dict[str, Any]]) -> list[tuple[int, int]]:
    """找出「assistant(tool_calls) + 其后紧跟的 tool 消息」这些组。

    返回 [(assistant 下标, 该组的 tool 消息数), ...]，按出现顺序。
    组的边界很重要：assistant 与它的 tool 结果必须**成对**处理，
    拆开会让 provider 直接拒（tool 消息缺 tool_call，或 tool_call 没有结果）。
    """
    groups: list[tuple[int, int]] = []
    index = 0
    total = len(messages)
    while index < total:
        if _is_tool_call_message(messages[index]):
            count = 0
            cursor = index + 1
            while cursor < total and messages[cursor].get("role") == "tool":
                count += 1
                cursor += 1
            groups.append((index, count))
            index = cursor
            continue
        index += 1
    return groups


def _oldest_droppable_history_index(messages: Sequence[dict[str, Any]]) -> int | None:
    """最旧的一条可以丢的历史消息下标（没有则 None）。

    不碰 system、tool 消息、assistant 的工具调用消息（那是组的一部分），
    也不碰最后一条 user 消息——那是当前这次输入，丢了就等于没回答。
    """
    last_user = -1
    for index, message in enumerate(messages):
        if message.get("role") == "user":
            last_user = index
    for index, message in enumerate(messages):
        role = message.get("role")
        if role in {"system", "tool"}:
            continue
        if role == "assistant" and message.get("tool_calls"):
            continue
        if index == last_user:
            continue
        return index
    return None


def _placeholder_for_tool_result(content: object) -> str:
    """把工具结果压成占位。

    保留 status 与消息结构（tool_call_id / name 都不动），只丢掉 payload。
    """
    status = "succeeded"
    try:
        payload = json.loads(str(content or "{}"))
    except (TypeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        status = str(payload.get("status") or status)
    return json.dumps(
        {"status": status, "result_omitted": True, "hint": _TOOL_RESULT_OMITTED_HINT},
        ensure_ascii=False,
    )


def trim_to_budget(
    messages: Sequence[dict[str, Any]],
    *,
    budget_chars: int,
) -> TrimOutcome:
    """把消息列表裁回预算内。

    裁剪必须保持消息序列合法——这是唯一的硬约束：

    - `assistant(tool_calls)` 与它后面的 tool 结果**成对**处理，
      不能只丢一半；
    - system 消息与「最后一条 user 消息」（当前这次输入）永远保留。

    裁剪阶梯（从损失最小到损失最大）：

    1. **整组丢弃最旧的工具调用组**——模型早就用完那些结果了；
       最后一组永远不整组丢（那是它刚调的工具，它要知道结果）；
    2. **让最旧的历史消息给工具结果让位**——system 与当前输入保留；
    3. **把工具结果的内容压成占位**（保留结构，只丢 payload），
       最新的那条不动。

    裁到底仍然超预算时，如实返回 `still_over_budget=True`。

    注意：**裁剪是不可逆的**。被丢弃的消息不会回来；被压成占位的结果
    也不会自己长回去——所以只在确实超预算时才动刀。
    """
    trimmed = [dict(message) for message in messages]
    before = measure_used_chars(trimmed)

    dropped_groups = 0
    truncated_results = 0
    dropped_history = 0

    def result() -> TrimOutcome:
        after = measure_used_chars(trimmed)
        return TrimOutcome(
            messages=trimmed,
            used_chars=after,
            dropped_tool_groups=dropped_groups,
            truncated_tool_results=truncated_results,
            dropped_history_messages=dropped_history,
            saved_chars=before - after,
            still_over_budget=after > budget_chars,
        )

    if before <= budget_chars:
        return result()

    # ① 整组丢弃最旧的工具调用组
    while True:
        # 只算「真的带着 tool 结果」的组。没有结果的组（畸形输入）不碰——
        # 删它是空操作，会让这个循环空转。
        groups = [group for group in _tool_groups(trimmed) if group[1] > 0]
        if len(groups) <= 1:
            break
        index, count = groups[0]
        length_before = len(trimmed)
        del trimmed[index : index + 1 + count]
        if len(trimmed) == length_before:
            break  # 没有实际删除任何东西，停下来而不是空转
        dropped_groups += 1
        if measure_used_chars(trimmed) <= budget_chars:
            return result()

    # ② 让最旧的历史消息给工具结果让位
    while measure_used_chars(trimmed) > budget_chars:
        victim = _oldest_droppable_history_index(trimmed)
        if victim is None:
            break
        del trimmed[victim]
        dropped_history += 1
    if measure_used_chars(trimmed) <= budget_chars:
        return result()

    # ③ 最后手段：把工具结果的内容压成占位。最新的一条不动。
    tool_indexes = [index for index, message in enumerate(trimmed) if message.get("role") == "tool"]
    for index in tool_indexes[:-1]:
        if measure_used_chars(trimmed) <= budget_chars:
            break
        original = trimmed[index].get("content")
        placeholder = _placeholder_for_tool_result(original)
        if len(placeholder) >= len(str(original or "")):
            continue
        trimmed[index] = {**trimmed[index], "content": placeholder}
        truncated_results += 1

    return result()
