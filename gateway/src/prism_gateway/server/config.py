"""L2 独立进程模式的配置。"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class ServerSettings:
    backend_url: str = "http://127.0.0.1:8000"
    service_key: str = ""
    listen: str = "0.0.0.0:8090"
    backend_timeout_seconds: float = 150.0
    message_timeout_seconds: float = 120.0
    max_inflight: int = 100
    media_max_bytes: int = 8 * 1024 * 1024

    def address(self) -> tuple[str, int]:
        parsed = urlparse(f"//{self.listen}")
        host = parsed.hostname or "0.0.0.0"
        port = parsed.port or 8090
        return host, port
