"""webhook_send：把一条消息推到群机器人。

**为什么不像 http_request 那样要主机白名单**：URL 来自 `config_fields`，
是人填的，模型只能提供正文——SSRF 的入口不在模型输入上。但私网仍然默认
拒绝：能配一个内网地址，不等于默认允许打内网。

**已知代价**：钉钉/飞书的 webhook URL 自带 token，当前只能明文存进
`agent_tool_configs`。等 `config_fields` 有 `secret` 类型后应改成引用。
"""

from __future__ import annotations

import ipaddress
import json
import socket
import sys
from urllib import error, parse, request

FORMATS = ("raw", "dingtalk", "feishu", "slack", "wecom")
MAX_TEXT = 4000
MAX_RESPONSE = 4096
SOCKET_TIMEOUT = 8.0
MAX_ERROR_CHARS = 200


class Invalid(Exception):
    """配置或参数不合法。"""


def _payload(fmt: str, text: str) -> dict:
    if fmt == "dingtalk":
        return {"msgtype": "text", "text": {"content": text}}
    if fmt == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if fmt == "wecom":
        return {"msgtype": "text", "text": {"content": text}}
    if fmt == "slack":
        return {"text": text}
    return {"text": text}


def _parse_url(raw: object) -> tuple[str, str, int]:
    if not isinstance(raw, str) or not raw.strip():
        raise Invalid("没有配置 webhook_url")
    parts = parse.urlsplit(raw.strip())
    if parts.scheme.lower() not in ("http", "https"):
        raise Invalid("webhook_url 只接受 http/https")
    if parts.username or parts.password:
        raise Invalid("webhook_url 里不能带用户名或密码")
    try:
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise Invalid("webhook_url 的端口不合法") from exc
    if not host:
        raise Invalid("webhook_url 缺少主机名")
    if port is None:
        port = 443 if parts.scheme.lower() == "https" else 80
    return raw.strip(), host.lower(), port


def _assert_public(host: str, port: int) -> None:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise Invalid(f"域名解析失败：{host}") from exc
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            continue
        if not parsed.is_global:
            raise Invalid(
                f"{host} 解析到非公网地址 {address}；"
                "要推内网机器人请显式开启 allow_private_networks"
            )


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    arguments = envelope.get("arguments") or {}
    config = envelope.get("config") or {}

    try:
        text = str(arguments.get("text") or "").strip()
        if not text:
            raise Invalid("text 不能为空")
        if len(text) > MAX_TEXT:
            raise Invalid(f"text 超过 {MAX_TEXT} 字符上限")

        fmt = str(config.get("format") or "raw").strip().lower()
        if fmt not in FORMATS:
            fmt = "raw"
        payload = _payload(fmt, text)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        if bool(arguments.get("dry_run")):
            print(
                json.dumps(
                    {
                        "ok": True,
                        "result": {
                            "dry_run": True,
                            "format": fmt,
                            "url": str(config.get("webhook_url") or ""),
                            "payload": payload,
                            "body_bytes": len(body),
                        },
                    },
                    ensure_ascii=False,
                )
            )
            return 0

        url, host, port = _parse_url(config.get("webhook_url"))

        if not bool(config.get("allow_private_networks")):
            _assert_public(host, port)

        req = request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        opener = request.build_opener(_NoRedirect())
        try:
            response = opener.open(req, timeout=SOCKET_TIMEOUT)
        except error.HTTPError as exc:
            response = exc
        except error.URLError as exc:
            raise Invalid(f"发送失败：{exc.reason}") from exc
        except TimeoutError as exc:
            raise Invalid("发送超时") from exc

        try:
            raw = response.read(MAX_RESPONSE)
            status = int(getattr(response, "code", 0) or 0)
        finally:
            response.close()

        result = {
            "status": status,
            "format": fmt,
            "delivered": 200 <= status < 300,
            "response": raw.decode("utf-8", errors="replace")[:500],
        }
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
        return 0
    except Invalid as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:MAX_ERROR_CHARS]}, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": f"发送失败：{exc}"}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
