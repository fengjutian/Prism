"""time_convert：时间戳 / ISO 8601 互转，按固定偏移显示。"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta, timezone


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    config = request.get("config") or {}

    raw = str(arguments.get("value") or "").strip()
    if not raw:
        print(json.dumps({"ok": False, "error": "value 不能为空"}, ensure_ascii=False))
        return 0

    try:
        offset = float(arguments.get("offset_hours", config.get("default_offset", 8)))
        zone = timezone(timedelta(hours=offset))
        if raw.isdigit() or (raw.startswith("-") and raw[1:].isdigit()):
            number = int(raw)
            seconds = number / 1000 if number > 10**11 else number
            moment = datetime.fromtimestamp(seconds, tz=UTC)
        else:
            moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError) as exc:
        print(json.dumps({"ok": False, "error": f"时间解析失败：{exc}"}, ensure_ascii=False))
        return 0

    local = moment.astimezone(zone)
    print(
        json.dumps(
            {
                "ok": True,
                "result": {
                    "unix": int(moment.timestamp()),
                    "utc": moment.astimezone(UTC).isoformat(),
                    "local": local.isoformat(),
                    "offset_hours": offset,
                },
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
