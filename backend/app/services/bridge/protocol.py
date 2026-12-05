"""实例互联（Bridge）的帧协议与编解码。

设计口径见 `docs/features/integrations/instance-bridge.md` §4.2。这里只放
**纯函数**：帧的形状、body 的 base64 包装、大小上限。传输（WS 客户端 /
WS 端点）分别在 `client.py` 与 `api/v1/integrations/bridge.py`。

为什么 body 一律 base64：
隧道既要过 JSON API，也要过 SSE 流和产物下载。文本/二进制混在一起时，
「按 UTF-8 传字符串」会在第一个二进制字节上炸掉，所以统一用 base64，
代价是 33% 体积——在 1 MB 单帧上限下可以接受。
"""

from __future__ import annotations

import base64
import json
from typing import Any

from app.core.config import settings

PROTOCOL_VERSION = 1

# 帧类型
HELLO = "hello"
HELLO_ACK = "hello_ack"
HELLO_ERROR = "hello_error"
TUNNEL_REQUEST = "tunnel_request"
TUNNEL_RESPONSE = "tunnel_response"
STREAM_START = "stream_start"
STREAM_CHUNK = "stream_chunk"
STREAM_END = "stream_end"
PING = "ping"
PONG = "pong"

# 隧道里允许透传的请求头。**绝不透传 Authorization / Cookie**：
# 对端用的是「每连接一个身份」，不是把发起侧的凭据搬过去。
FORWARDED_REQUEST_HEADERS = ("content-type", "accept", "accept-language", "if-none-match")
# 回程里不该透传的逐跳头。转发它们会让本地客户端按对端的 chunked 长度读流。
HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "transfer-encoding",
        "content-length",
        "upgrade",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
    }
)

FRAME_OVERHEAD_BYTES = 64


class FrameTooLarge(ValueError):
    """单帧超过 `BRIDGE_MAX_FRAME_BYTES`。"""


def encode_body(data: bytes) -> str:
    return base64.b64encode(data or b"").decode("ascii")


def decode_body(value: str | None) -> bytes:
    if not value:
        return b""
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except Exception as exc:  # 非法 base64 是协议违规，不该静默当空 body
        raise ValueError("body 不是合法 base64") from exc


def encode_frame(frame: dict[str, Any]) -> str:
    """dict → 一帧文本。超限抛 `FrameTooLarge`（**不做分片**）。"""
    text = json.dumps(frame, ensure_ascii=False, separators=(",", ":"), default=str)
    size = len(text.encode("utf-8"))
    limit = int(settings.bridge_max_frame_bytes)
    if size > limit:
        raise FrameTooLarge(f"帧 {size} 字节超过上限 {limit}")
    return text


def decode_frame(text: str | bytes) -> dict[str, Any]:
    if isinstance(text, bytes):
        if len(text) > int(settings.bridge_max_frame_bytes):
            raise FrameTooLarge("帧超过上限")
        text = text.decode("utf-8")
    elif len(text.encode("utf-8")) > int(settings.bridge_max_frame_bytes):
        raise FrameTooLarge("帧超过上限")
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("type"), str):
        raise ValueError("帧必须是带 type 的对象")
    return data


def hello_frame(*, connection_id: str, instance_id: str, peer_base_url: str = "") -> dict[str, Any]:
    return {
        "type": HELLO,
        "protocol": PROTOCOL_VERSION,
        "connection_id": connection_id,
        "instance_id": instance_id,
        "peer_base_url": peer_base_url,
        "capabilities": ["agents", "conversations", "messages", "runs", "artifacts"],
    }


def hello_ack(frame: dict[str, Any], *, instance_id: str, peer_user_id: str = "") -> dict[str, Any]:
    return {
        "type": HELLO_ACK,
        "protocol": PROTOCOL_VERSION,
        "connection_id": frame.get("connection_id", ""),
        "instance_id": instance_id,
        "peer_user_id": peer_user_id,
        "capabilities": frame.get("capabilities", []),
    }


def request_frame(
    *,
    request_id: str,
    method: str,
    path: str,
    query: str = "",
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> dict[str, Any]:
    return {
        "type": TUNNEL_REQUEST,
        "request_id": request_id,
        "method": method.upper(),
        "path": path,
        "query": query,
        # 过滤放在**构造函数**里而不是调用方：漏调一次就等于把 Authorization
        # 搬到了对端。
        "headers": filtered_request_headers(headers),
        "body": encode_body(body),
    }


def response_frame(
    *, request_id: str, status: int, headers: dict[str, str] | None = None, body: bytes = b""
) -> dict[str, Any]:
    return {
        "type": TUNNEL_RESPONSE,
        "request_id": request_id,
        "status": int(status),
        "headers": headers or {},
        "body": encode_body(body),
    }


def filtered_request_headers(headers: dict[str, str] | None) -> dict[str, str]:
    if not headers:
        return {}
    allowed = set(FORWARDED_REQUEST_HEADERS)
    return {key.lower(): str(value) for key, value in headers.items() if key.lower() in allowed}


def filtered_response_headers(headers: list[tuple[bytes, bytes]] | dict[str, str]) -> dict[str, str]:
    items = (
        headers.items()
        if isinstance(headers, dict)
        else ((k.decode("latin-1"), v.decode("latin-1")) for k, v in headers)
    )
    return {str(key).lower(): str(value) for key, value in items if str(key).lower() not in HOP_BY_HOP_HEADERS}
