"""ip_calc：网段计算与归属判断。

用标准库 ``ipaddress``——手算掩码、/31 与 /32 的特殊性、IPv6 没有广播地址
这些细节，写错一次就是一次线上误判。这里只做展示，不做分配规划。
"""

from __future__ import annotations

import ipaddress
import json
import sys


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    arguments = envelope.get("arguments") or {}
    raw = str(arguments.get("cidr") or "").strip()
    if not raw:
        print(json.dumps({"ok": False, "error": "cidr 不能为空"}, ensure_ascii=False))
        return 0

    try:
        network = ipaddress.ip_network(raw, strict=False)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": f"不是合法的网段：{exc}"}, ensure_ascii=False))
        return 0

    if network.version == 4:
        broadcast = str(network.broadcast_address)
        if network.prefixlen < 31:
            first_host: str = str(network.network_address + 1)
            last_host: str = str(network.broadcast_address - 1)
            host_count = max(0, network.num_addresses - 2)
        elif network.prefixlen == 31:
            # RFC 3021：/31 是两个可用地址的点对点网段，没有网络/广播之分。
            first_host = str(network.network_address)
            last_host = broadcast
            host_count = 2
        else:
            first_host = last_host = str(network.network_address)
            host_count = 1
    else:
        first_host = str(network.network_address)
        last_host = str(network.network_address + network.num_addresses - 1)
        broadcast = ""
        host_count = network.num_addresses

    result: dict = {
        "cidr": str(network),
        "version": network.version,
        "network": str(network.network_address),
        "netmask": str(network.netmask),
        "prefixlen": network.prefixlen,
        "broadcast": broadcast,
        "first_host": first_host,
        "last_host": last_host,
        "num_addresses": network.num_addresses,
        "host_count": host_count,
        "is_private": network.is_private,
        "is_global": network.is_global,
    }

    address = str(arguments.get("address") or "").strip()
    if address:
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": f"address 不合法：{exc}"}, ensure_ascii=False))
            return 0
        result["address"] = str(parsed)
        result["address_in_network"] = parsed in network
        result["address_is_private"] = parsed.is_private

    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
