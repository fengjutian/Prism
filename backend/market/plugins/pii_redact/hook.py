"""pii_redact：工具调用前后对参数与结果做 PII 脱敏。

协议见 docs/features/tools/plugin-hooks.md：

- ``before_tool``：返回 ``{"ok": true, "arguments": {...}}``，平台用改写后的参数执行；
- ``after_tool``：返回 ``{"ok": true, "result": {...}}``，脱敏后的结果才进上下文与审计。

三条刻意取舍：

1. **规则固定**。钩子拿不到 ``config_fields``（见 plugin-expansion-plan.md §3.4），
   所以不提供「保留后几位」这类每 Agent 配置——要可配置得先改协议。
2. **只改字符串值**。数字、布尔、键名不动，避免把一次正常调用改成另一种语义。
3. **失败放行由宿主保证**：这个脚本自己只吞吐 JSON，不抛栈。
"""

from __future__ import annotations

import json
import re
import sys

MAX_DEPTH = 12
MAX_NODES = 20000
MASK = "***"

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 身份证先于银行卡：18 位纯数字两者都能匹配，先按更强的规则打码。
ID_CARD = re.compile(r"(?<!\d)(\d{17}[\dXx])(?!\d)")
BANK_CARD = re.compile(r"(?<!\d)(\d{16,19})(?!\d)")
PHONE = re.compile(r"(?<!\d)(?:\+?86[\s-]?)?(1[3-9]\d{9})(?!\d)")
SENSITIVE_KEY = re.compile(
    r"(?i)(?:^|[_-])(password|passwd|pwd|secret|token|api[_-]?key|apikey|"
    r"authorization|cookie|credential|private[_-]?key)$"
)


def _mask_email(match: re.Match[str]) -> str:
    value = match.group(0)
    local, _, domain = value.partition("@")
    return f"{local[:1]}{MASK}@{domain}"


def _mask_id_card(match: re.Match[str]) -> str:
    value = match.group(0)
    return f"{value[:3]}{'*' * (len(value) - 7)}{value[-4:]}"


def _mask_bank_card(match: re.Match[str]) -> str:
    value = match.group(0)
    if len(value) <= 8:
        return MASK
    return f"{value[:4]}{'*' * (len(value) - 8)}{value[-4:]}"


def _mask_phone(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    if digits.startswith("86") and len(digits) == 13:
        digits = digits[2:]
    if len(digits) != 11:
        return MASK
    return f"{digits[:3]}****{digits[-4:]}"


def _redact_text(text: str) -> str:
    text = EMAIL.sub(_mask_email, text)
    text = ID_CARD.sub(_mask_id_card, text)
    text = BANK_CARD.sub(_mask_bank_card, text)
    text = PHONE.sub(_mask_phone, text)
    return text


def _redact(value: object, depth: int, budget: list[int]) -> object:
    budget[0] += 1
    if depth > MAX_DEPTH or budget[0] > MAX_NODES:
        return value
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, dict):
        cleaned: dict = {}
        for key, item in value.items():
            if isinstance(key, str) and SENSITIVE_KEY.search(key):
                cleaned[key] = MASK
            else:
                cleaned[key] = _redact(item, depth + 1, budget)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth + 1, budget) for item in value]
    return value


def main() -> int:
    try:
        event = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "事件不是合法 JSON"}, ensure_ascii=False))
        return 0

    kind = event.get("event")
    if kind == "before_tool":
        arguments = event.get("arguments") or {}
        print(
            json.dumps(
                {"ok": True, "arguments": _redact(arguments, 0, [0])},
                ensure_ascii=False,
            )
        )
    elif kind == "after_tool":
        result = event.get("result") or {}
        print(
            json.dumps(
                {"ok": True, "result": _redact(result, 0, [0])},
                ensure_ascii=False,
            )
        )
    else:
        print(json.dumps({"ok": True}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
