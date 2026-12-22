"""`prism-gateway serve` 命令行入口。

库本身不读环境变量；只有这个显式启动的进程会读，方便容器里用
`CHANNEL_GATEWAY_*` 注入配置。
"""

from __future__ import annotations

import argparse
import os
from functools import partial
from importlib import import_module

from prism_gateway.server.app import create_app
from prism_gateway.server.config import ServerSettings

_load_uvicorn = partial(import_module, "uvicorn")



def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="prism-gateway")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="启动独立网关进程")
    serve.add_argument(
        "--listen",
        default=os.environ.get("CHANNEL_GATEWAY_LISTEN", "0.0.0.0:8090"),
        help="监听地址，默认 0.0.0.0:8090",
    )
    serve.add_argument(
        "--backend",
        default=os.environ.get("CHANNEL_GATEWAY_BACKEND_URL", "http://127.0.0.1:8000"),
        help="后端基址，默认 http://127.0.0.1:8000",
    )
    serve.add_argument(
        "--service-key",
        default=os.environ.get("CHANNEL_GATEWAY_SERVICE_KEY", ""),
        help="服务凭据；必须与后端 CHANNEL_GATEWAY_SERVICE_KEY 一致",
    )
    serve.add_argument(
        "--log-level",
        default=os.environ.get("CHANNEL_GATEWAY_LOG_LEVEL", "info"),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not args.service_key:
        raise SystemExit("缺少 --service-key / CHANNEL_GATEWAY_SERVICE_KEY")
    settings = ServerSettings(
        backend_url=args.backend,
        service_key=args.service_key,
        listen=args.listen,
    )
    host, port = settings.address()
    uvicorn = _load_uvicorn()

    uvicorn.run(create_app(settings), host=host, port=port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
