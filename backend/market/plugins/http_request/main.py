"""http_request：按主机白名单发起一次 HTTP 请求。

安全模型见 docs/features/tools/plugin-expansion-plan.md §2：

- 白名单默认空（一个都不许发），只认清单里匹配的 host:port；
- 不跟随重定向（3xx 原样返回，避免用允许的域跳到任意地方）；
- 私网/回环地址默认拒绝，`allow_private_networks=true` 才放行；
- 写方法要 `allow_write_methods=true`；
- `dry_run` 只回显请求，不发网络（内置供给的冒烟测试靠它保持离线）。
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import sys
from urllib import error, parse, request

METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
DEFAULT_MAX_RESPONSE = 32768
MAX_RESPONSE_LIMIT = 60000
MAX_BODY_BYTES = 32 * 1024
MAX_HEADERS = 32
SOCKET_TIMEOUT = 20.0
BLOCKED_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "upgrade"}
RETURNED_HEADERS = ("content-type", "content-length", "location", "retry-after", "x-request-id")


class Denied(Exception):
    """请求在发出前就被拒绝（参数或安全边界）。"""


def _fail(message: str) -> dict:
    return {"ok": False, "error": message}


def _split_hosts(raw: object) -> list[str]:
    return [item.strip().lower() for item in re.split(r"[\s,;]+", str(raw or "")) if item.strip()]


def _normalise_entry(entry: str) -> tuple[str, int | None]:
    """把白名单条目规范成 (host, port)。允许运维顺手粘 URL。"""
    entry = re.sub(r"^[a-z][a-z0-9+.-]*://", "", entry.strip().lower())
    entry = entry.split("/", 1)[0]
    port: int | None = None
    if entry.count(":") == 1 and not entry.startswith("["):
        host, _, port_text = entry.partition(":")
        if port_text.isdigit():
            entry, port = host, int(port_text)
    return entry, port


def _host_allowed(host: str, port: int, entries: list[str]) -> bool:
    for raw in entries:
        pattern, entry_port = _normalise_entry(raw)
        if entry_port is not None and entry_port != port:
            continue
        if pattern.startswith("*."):
            suffix = pattern[2:]
            # `*.example.com` 只匹配子域：裸域要单独写，避免「一条通配吃掉整个域」。
            if host.endswith("." + suffix) and host != suffix:
                return True
        elif host == pattern:
            return True
    return False


def _assert_public(host: str, port: int) -> None:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise Denied(f"域名解析失败：{host}") from exc
    if not infos:
        raise Denied(f"域名解析失败：{host}")
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            continue
        if not parsed.is_global:
            raise Denied(
                f"{host} 解析到非公网地址 {address}；"
                "要访问内网请显式开启 allow_private_networks"
            )


def _clean_headers(raw: object) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise Denied("headers 必须是对象")
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip()
        text = str(value)
        if not name:
            continue
        if any(char in name + text for char in ("\r", "\n")):
            raise Denied("请求头里不能有换行")
        if name.lower() in BLOCKED_HEADERS:
            continue
        if len(cleaned) >= MAX_HEADERS:
            raise Denied(f"请求头太多（上限 {MAX_HEADERS} 个）")
        cleaned[name] = text
    return cleaned


def _query_pairs(raw: object) -> list[tuple[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, dict):
        raise Denied("query 必须是对象")
    pairs: list[tuple[str, str]] = []
    for key, value in raw.items():
        if value is None:
            continue
        if isinstance(value, list):
            pairs.extend((str(key), str(item)) for item in value)
        else:
            pairs.append((str(key), str(value)))
    return pairs


def _parse_url(raw: object) -> tuple[parse.SplitResult, str, int]:
    if not isinstance(raw, str) or not raw.strip():
        raise Denied("url 不能为空")
    parts = parse.urlsplit(raw.strip())
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise Denied("只接受 http/https 地址")
    if parts.username or parts.password:
        raise Denied("url 里不能带用户名或密码")
    try:
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise Denied("端口不合法") from exc
    if not host:
        raise Denied("url 缺少主机名")
    if port is None:
        port = 443 if scheme == "https" else 80
    return parts, host.lower(), port


def _build_url(parts: parse.SplitResult, extra: list[tuple[str, str]]) -> str:
    existing = parse.parse_qsl(parts.query, keep_blank_values=True)
    query = parse.urlencode(existing + extra)
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path or "/", query, ""))


def _prepare_body(arguments: dict) -> tuple[bytes, bool]:
    """返回 (请求体字节, 是否 JSON)。json_body 与 body 只能给一个。"""
    json_body = arguments.get("json_body")
    body = arguments.get("body")
    if json_body is not None and body is not None:
        raise Denied("json_body 与 body 只能给一个")
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        is_json = True
    elif body is not None:
        data = str(body).encode("utf-8")
        is_json = False
    else:
        data = b""
        is_json = False
    if len(data) > MAX_BODY_BYTES:
        raise Denied(f"请求体超过 {MAX_BODY_BYTES // 1024} KB")
    return data, is_json


class _NoRedirect(request.HTTPRedirectHandler):
    """不跟随重定向：跟随等于允许的域可以 302 到任意地方。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _decode(raw: bytes, response_headers) -> tuple[str, str]:
    charset = ""
    if response_headers is not None:
        try:
            charset = response_headers.get_content_charset() or ""
        except AttributeError:
            charset = ""
    for candidate in (charset, "utf-8"):
        if not candidate:
            continue
        try:
            return raw.decode(candidate, errors="replace"), candidate
        except LookupError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def _send(method: str, url: str, headers: dict[str, str], data: bytes, limit: int) -> dict:
    req = request.Request(url, data=data if data else None, headers=headers, method=method)
    opener = request.build_opener(_NoRedirect())
    try:
        response = opener.open(req, timeout=SOCKET_TIMEOUT)
    except error.HTTPError as exc:
        # 4xx/5xx 是**响应**，不是插件失败：把状态码和响应体交给模型判断。
        response = exc
    except error.URLError as exc:
        raise Denied(f"请求失败：{exc.reason}") from exc
    except TimeoutError as exc:
        raise Denied("请求超时") from exc
    except (OSError, ValueError) as exc:
        raise Denied(f"请求失败：{exc}") from exc

    try:
        raw = response.read(limit + 1)
        response_headers = response.headers
    finally:
        response.close()

    truncated = len(raw) > limit
    if truncated:
        raw = raw[:limit]

    text, _charset = _decode(raw, response_headers)
    result: dict = {
        "status": int(getattr(response, "code", 0) or 0),
        "url": url,
        "content_type": (response_headers.get("Content-Type") if response_headers else "") or "",
        "size": len(raw),
        "truncated": truncated,
    }

    parsed_json = None
    try:
        parsed_json = json.loads(text)
    except ValueError:
        parsed_json = None
    if parsed_json is not None:
        result["json"] = parsed_json
    else:
        result["text"] = text

    if response_headers is not None:
        picked = {
            name: response_headers.get(name)
            for name in RETURNED_HEADERS
            if response_headers.get(name)
        }
        if picked:
            result["headers"] = picked
    return result


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps(_fail("请求不是合法 JSON"), ensure_ascii=False))
        return 0

    arguments = envelope.get("arguments") or {}
    config = envelope.get("config") or {}

    try:
        method = str(arguments.get("method") or "GET").upper()
        if method not in METHODS:
            raise Denied(f"不支持的方法 {method}")
        parts, host, port = _parse_url(arguments.get("url"))
        headers = _clean_headers(arguments.get("headers"))
        extra_query = _query_pairs(arguments.get("query"))
        final_url = _build_url(parts, extra_query)
        data, is_json = _prepare_body(arguments)
        if method in ("GET", "HEAD") and data:
            raise Denied(f"{method} 不能带请求体")
        if is_json and not any(name.lower() == "content-type" for name in headers):
            headers["Content-Type"] = "application/json; charset=utf-8"

        if bool(arguments.get("dry_run")):
            print(
                json.dumps(
                    {
                        "ok": True,
                        "result": {
                            "dry_run": True,
                            "method": method,
                            "url": final_url,
                            "headers": sorted(headers),
                            "body_bytes": len(data),
                            "write_method": method in WRITE_METHODS,
                        },
                    },
                    ensure_ascii=False,
                )
            )
            return 0

        entries = _split_hosts(config.get("allowed_hosts"))
        if not entries:
            raise Denied("没有配置 allowed_hosts，拒绝一切请求（请先在 Agent 工具配置里填主机白名单）")
        if not _host_allowed(host, port, entries):
            raise Denied(f"{host}:{port} 不在 allowed_hosts 里")
        if method in WRITE_METHODS and not bool(config.get("allow_write_methods")):
            raise Denied(f"{method} 是写方法，需要先开启 allow_write_methods")
        if not bool(config.get("allow_private_networks")):
            _assert_public(host, port)

        try:
            limit = int(config.get("max_response_bytes") or DEFAULT_MAX_RESPONSE)
        except (TypeError, ValueError):
            limit = DEFAULT_MAX_RESPONSE
        limit = max(1024, min(limit, MAX_RESPONSE_LIMIT))

        result = _send(method, final_url, headers, data, limit)
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
        return 0
    except Denied as exc:
        print(json.dumps(_fail(str(exc)), ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
