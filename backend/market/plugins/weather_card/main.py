"""weather_card：返回一个结构化结果，界面由插件自带的 ESM 画。

这里不联网：内置插件应该开箱即用、不依赖外部服务。
返回的 ``result`` 同时带 ``data``（给插件界面用）和 ``text``（纯文本回退）。
"""

from __future__ import annotations

import json
import sys

# 演示用的固定样本，按城市名做确定性的“预报”
SAMPLES = {
    "北京": (26, 18, "晴"),
    "上海": (29, 24, "多云"),
    "深圳": (32, 27, "阵雨"),
}


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    config = request.get("config") or {}

    city = str(arguments.get("city") or "").strip()
    if not city:
        print(json.dumps({"ok": False, "error": "city 不能为空"}, ensure_ascii=False))
        return 0

    high, low, summary = SAMPLES.get(city, (25, 20, "未知"))
    if config.get("unit") == "fahrenheit":
        high, low = round(high * 9 / 5 + 32), round(low * 9 / 5 + 32)
        unit = "°F"
    else:
        unit = "°C"

    result = {
        "data": {
            "city": city,
            "high": high,
            "low": low,
            "summary": summary,
            "unit": unit,
        },
        "text": f"{city}：{summary}，{low}{unit} ~ {high}{unit}",
    }
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
