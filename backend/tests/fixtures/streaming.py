"""SSE 流的读取助手。

测试里要反复「发起一次流式运行并把事件收齐」，这段解析逻辑放在
fixtures 里，各测试文件不再各写一份。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient


def parse_sse(lines) -> list[dict[str, Any]]:
    """把 SSE 行解析成 [{type, ...payload}]。"""

    events: list[dict[str, Any]] = []
    name = "message"
    for line in lines:
        line = line.rstrip("\n")
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            payload = json.loads(line[5:].strip())
            events.append({"type": name, **payload})
    return events


def stream_events(
    client: TestClient,
    conversation_id: str,
    content: str = "你好",
) -> list[dict[str, Any]]:
    """发起一次流式运行并收齐所有事件。"""

    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        json={"content": content},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        return parse_sse(response.iter_lines())
