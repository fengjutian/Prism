"""chart_card：校验并归一化图表数据，绘制交给插件自带的 SVG 界面。

值不值得做成一个「只搬数据」的工具：值得。模型直接输出一大段 JSON 时，
前端只能当文本看；走一次工具调用，结果带上 ``renderer = chart_card``
的约定，界面才会出图。校验放在这里，画的时候就不用再防御脏数据。
"""

from __future__ import annotations

import json
import math
import sys

MAX_LABELS = 50
MAX_SERIES = 6
MAX_TITLE = 200


class Invalid(Exception):
    """数据不合法。"""


def _as_number(value: object) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Invalid("series.values 只能放数字")
    if not math.isfinite(float(value)):
        raise Invalid("series.values 里不能有 NaN / Infinity")
    return value


def _normalise(arguments: dict) -> dict:
    kind = str(arguments.get("kind") or "bar").strip().lower()
    if kind not in ("bar", "line", "pie"):
        raise Invalid("kind 只能是 bar / line / pie")

    labels = arguments.get("labels")
    if not isinstance(labels, list) or not labels:
        raise Invalid("labels 必须是非空数组")
    if len(labels) > MAX_LABELS:
        raise Invalid(f"labels 最多 {MAX_LABELS} 个")
    clean_labels = [str(item) for item in labels]

    series = arguments.get("series")
    if not isinstance(series, list) or not series:
        raise Invalid("series 必须是非空数组")
    if len(series) > MAX_SERIES:
        raise Invalid(f"series 最多 {MAX_SERIES} 条")

    clean_series = []
    for index, item in enumerate(series):
        if not isinstance(item, dict):
            raise Invalid(f"series[{index}] 必须是对象")
        name = str(item.get("name") or "").strip()
        if not name:
            raise Invalid(f"series[{index}].name 不能为空")
        values = item.get("values")
        if not isinstance(values, list):
            raise Invalid(f"series[{index}].values 必须是数组")
        if len(values) != len(clean_labels):
            raise Invalid(
                f"series[{index}].values 有 {len(values)} 个值，"
                f"labels 有 {len(clean_labels)} 个，两者必须一致"
            )
        clean_series.append({"name": name[:60], "values": [_as_number(v) for v in values]})

    title = str(arguments.get("title") or "").strip()[:MAX_TITLE]
    return {
        "kind": kind,
        "title": title,
        "labels": clean_labels,
        "series": clean_series,
        "show_values": bool(arguments.get("show_values", True)),
    }


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    try:
        data = _normalise(envelope.get("arguments") or {})
    except Invalid as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 0

    print(
        json.dumps(
            {"ok": True, "result": {"data": data, "points": len(data["labels"])}},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
