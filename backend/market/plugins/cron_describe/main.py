"""cron_describe：解释 5 段 cron，并算出接下来几次运行时间。

两个取舍：

1. **扫描而不是解方程**。按天/小时/分钟逐级跳到下一个候选，最坏 3 年
   （约 150 万分钟）也会提前命中；直接按分钟硬扫在 `0 0 29 2 *` 上会卡很久，
   所以这里先跳月、再跳天、再跳小时。
2. **描述是有限模板**。命中「每天 / 每周 / 每月 / 每年 / 每 N 分钟」就说人话，
   不命中就老实说「自定义计划」——不硬编一个半吊子自然语言生成器。
"""

from __future__ import annotations

import datetime as dt
import json
import sys

MAX_SCAN_DAYS = 366 * 3
MAX_ERROR_CHARS = 200

MONTH_NAMES = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
DOW_NAMES = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
CN_DOW = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]


class Invalid(Exception):
    """表达式不合法。"""


def _value(token: str, names: dict[str, int] | None) -> int:
    token = token.strip().lower()
    if names and token in names:
        return names[token]
    if not token.isdigit():
        raise Invalid(f"无法识别的字段值 {token!r}")
    return int(token)


def _parse_field(
    text: str,
    low: int,
    high: int,
    *,
    names: dict[str, int] | None = None,
    allow_seven: bool = False,
) -> set[int]:
    values: set[int] = set()
    upper = 7 if allow_seven else high
    for part in text.split(","):
        part = part.strip().lower()
        if not part:
            raise Invalid("字段里有空项")
        step = 1
        if "/" in part:
            base, _, step_text = part.partition("/")
            if not step_text.isdigit() or int(step_text) <= 0:
                raise Invalid(f"步长不合法：{part!r}")
            step = int(step_text)
            part = base.strip()
        if part == "*":
            start, end = low, upper
        elif "-" in part:
            left, _, right = part.partition("-")
            start, end = _value(left, names), _value(right, names)
        else:
            start = end = _value(part, names)
        if start > end or start < low or end > upper:
            raise Invalid(f"字段超出范围：{part!r}")
        values.update(range(start, end + 1, step))
    if allow_seven:
        values = {0 if item == 7 else item for item in values}
    return values


def _parse(expression: str) -> dict[str, set[int]]:
    fields = expression.split()
    if len(fields) != 5:
        raise Invalid("cron 必须是 5 段（分 时 日 月 周）")
    minute, hour, dom, month, dow = fields
    return {
        "minute": _parse_field(minute, 0, 59),
        "hour": _parse_field(hour, 0, 23),
        "dom": _parse_field(dom, 1, 31),
        "month": _parse_field(month, 1, 12, names=MONTH_NAMES),
        "dow": _parse_field(dow, 0, 6, names=DOW_NAMES, allow_seven=True),
    }


def _is_all(values: set[int], low: int, high: int) -> bool:
    return values == set(range(low, high + 1))


def _contiguous(values: list[int]) -> bool:
    return values == list(range(values[0], values[-1] + 1)) if values else False


def _dow_text(values: set[int]) -> str:
    ordered = sorted(values)
    if len(ordered) == 1:
        return CN_DOW[ordered[0]]
    if _contiguous(ordered):
        return f"{CN_DOW[ordered[0]]}至{CN_DOW[ordered[-1]]}"
    return "、".join(CN_DOW[item] for item in ordered)


def _dom_text(values: set[int]) -> str:
    ordered = sorted(values)
    if len(ordered) == 1:
        return str(ordered[0])
    if len(ordered) > 2 and _contiguous(ordered):
        return f"{ordered[0]} 至 {ordered[-1]}"
    return "、".join(str(item) for item in ordered)


def _step_of(values: set[int], period: int) -> int:
    """识别 `*/n` 这类等步长集合（0,15,30,45 → 15）。"""
    if len(values) < 2:
        return 0
    ordered = sorted(values)
    step = ordered[1] - ordered[0]
    if step <= 1:
        return 0
    if ordered == list(range(0, period, step)):
        return step
    return 0


def _describe(parsed: dict[str, set[int]]) -> str:
    minutes = parsed["minute"]
    hours = parsed["hour"]
    doms = parsed["dom"]
    months = parsed["month"]
    dows = parsed["dow"]
    minute_all = _is_all(minutes, 0, 59)
    hour_all = _is_all(hours, 0, 23)
    dom_all = _is_all(doms, 1, 31)
    month_all = _is_all(months, 1, 12)
    dow_all = _is_all(dows, 0, 6)

    if minute_all and hour_all:
        return "每分钟" if (dom_all and month_all and dow_all) else "自定义计划"

    if hour_all and not minute_all:
        step = _step_of(minutes, 60)
        if step:
            return f"每 {step} 分钟"
        if len(minutes) == 1:
            minute = next(iter(minutes))
            return "每小时整点" if minute == 0 else f"每小时第 {minute} 分钟"
        return "自定义计划"

    hour_step = _step_of(hours, 24)
    if hour_step and len(minutes) == 1:
        return f"每 {hour_step} 小时第 {next(iter(minutes))} 分钟"

    if len(hours) == 1 and len(minutes) == 1:
        hour = next(iter(hours))
        minute = next(iter(minutes))
        clock = f"{hour:02d}:{minute:02d}"
        if dom_all and dow_all:
            if month_all:
                return f"每天 {clock}"
            if len(months) == 1:
                return f"每年 {next(iter(months))} 月的每天 {clock}"
            return f"每年 {_dom_text(months)} 月的每天 {clock}"
        if dow_all:
            if month_all:
                return f"每月 {_dom_text(doms)} 日 {clock}"
            if len(months) == 1:
                return f"每年 {next(iter(months))} 月 {_dom_text(doms)} 日 {clock}"
            return "自定义计划"
        if dom_all:
            return f"每{_dow_text(dows)} {clock}"
        return f"每月 {_dom_text(doms)} 日或每{_dow_text(dows)} {clock}"

    return "自定义计划"


def _day_matches(day: dt.date, parsed: dict[str, set[int]], dom_all: bool, dow_all: bool) -> bool:
    if day.month not in parsed["month"]:
        return False
    dom_ok = day.day in parsed["dom"]
    dow_ok = ((day.weekday() + 1) % 7) in parsed["dow"]
    if dom_all:
        return dow_ok
    if dow_all:
        return dom_ok
    # 日与星期同时受限：按 cron 的 OR 语义。
    return dom_ok or dow_ok


def _next_runs(parsed: dict[str, set[int]], count: int, now: dt.datetime) -> list[str]:
    minutes = parsed["minute"]
    hours = parsed["hour"]
    dom_all = _is_all(parsed["dom"], 1, 31)
    dow_all = _is_all(parsed["dow"], 0, 6)
    cursor = now.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    limit = cursor + dt.timedelta(days=MAX_SCAN_DAYS)
    found: list[str] = []

    while cursor < limit and len(found) < count:
        if cursor.month not in parsed["month"]:
            year = cursor.year + (1 if cursor.month == 12 else 0)
            month = 1 if cursor.month == 12 else cursor.month + 1
            cursor = cursor.replace(year=year, month=month, day=1, hour=0, minute=0)
            continue
        if not _day_matches(cursor.date(), parsed, dom_all, dow_all):
            cursor = (cursor + dt.timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if cursor.hour not in hours:
            cursor = (cursor + dt.timedelta(hours=1)).replace(minute=0)
            continue
        if cursor.minute not in minutes:
            cursor += dt.timedelta(minutes=1)
            continue
        found.append(cursor.isoformat(timespec="seconds"))
        cursor += dt.timedelta(minutes=1)
    return found


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    arguments = envelope.get("arguments") or {}
    expression = str(arguments.get("expression") or "").strip()
    try:
        count = int(arguments.get("count", 3))
    except (TypeError, ValueError):
        count = 3
    count = max(1, min(count, 10))

    try:
        parsed = _parse(expression)
    except Invalid as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:MAX_ERROR_CHARS]}, ensure_ascii=False))
        return 0

    runs = _next_runs(parsed, count, dt.datetime.now())
    if not runs:
        print(
            json.dumps(
                {"ok": False, "error": f"「{expression}」在未来 3 年内没有运行时间"},
                ensure_ascii=False,
            )
        )
        return 0

    result: dict = {
        "expression": expression,
        "description": _describe(parsed),
        "next_runs": runs,
        "valid": True,
        "timezone": "server-local",
    }
    if len(runs) < count:
        result["note"] = f"未来 3 年内只找到 {len(runs)} 次运行"
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
