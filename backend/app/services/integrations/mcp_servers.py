"""MCP 服务器清单：环境变量声明 + 受管目录里已安装的服务器。

**信任模型是本模块唯一需要认真读的部分。**

一条 MCP 服务器清单里的 ``command`` 就是**一次任意进程启动**——把服务器装进
受管目录，等于把任意代码放到宿主上跑。所以权限分成两半：

- **声明 / 安装 / 卸载**是运维或平台超管的事：运维写环境变量 ``MCP_SERVERS``，
  平台超管从 MCP 市场把服务器装进受管目录；
- **租户侧只读 + 引用**：租户管理员可以看清单、可以把自己租户的 MCP 工具
  注册进来（``tool_definitions.config.server`` 里只存服务器名），
  但**没有任何 API 能让租户写入 command / args / env**。

这与 `app/services/integrations/plugin_market.py` 是同一条论证，只是 MCP 这边多了一个
「已安装目录」来源：插件市场装完落在插件目录，MCP 装完落在受管目录。

本模块只做「把两处来源合并成一份清单」，不做权限判定——权限在
`app/api/v1/tools/mcp_servers.py` 与 `app/api/deps.py` 里。

**两种传输**：stdio（本地子进程，填 ``command``）与 streamable-http
（填 ``url`` + ``headers``）。**url 非空即走 http**，否则走 stdio；
两者都为空是配错了，按既有风格「跳过并记日志」，不让它拖垮整个清单接口。
http 那边的请求头与 ``env`` 一样是**凭据**：列表接口只给名，不给值。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import McpServerConfig, settings
from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

# 清单文件名：一个服务器一个子目录，目录里放一份 mcp.json。
MANIFEST_FILENAME = "mcp.json"
# 服务器名同时是目录名，必须是安全的路径段：不含分隔符、不以点开头。
# 这样 ".."、"../x"、"a/b" 一律进不来，路径穿越在名字这一层就被挡掉。
MCP_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_TIMEOUT_SECONDS = 300.0
MAX_DESCRIPTION = 500

# 清单来源：env（运维用环境变量声明）/ installed（平台超管从市场装进来）
SOURCE_ENV = "env"
SOURCE_INSTALLED = "installed"

# 传输类型：stdio（本地子进程）/ http（streamable-http）
TRANSPORT_STDIO = "stdio"
TRANSPORT_HTTP = "http"


@dataclass(frozen=True)
class McpServerSpec:
    """一个 MCP 服务器的启动配置。"""

    name: str
    description: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    # env / installed
    source: str = SOURCE_ENV
    # streamable-http 的地址与请求头（请求头是凭据，列表接口只给名）
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def transport(self) -> str:
        """传输类型：**url 非空 ⇒ streamable-http，否则 stdio**。

        做成属性而不是字段，免得两处真相打架（清单改了 url 却还写着 stdio）。
        """
        return TRANSPORT_HTTP if self.url.strip() else TRANSPORT_STDIO

    def to_read(self) -> dict[str, Any]:
        """给 DTO 用的字典。

        **只给环境变量与请求头的名，不给值**：值是凭据，不该随列表接口出去。
        """
        return {
            "name": self.name,
            "description": self.description,
            "command": self.command,
            "args": list(self.args),
            "env_keys": sorted(self.env),
            "header_keys": sorted(self.headers),
            "url": self.url,
            "transport": self.transport,
            "timeout_seconds": self.timeout_seconds,
            "source": self.source,
        }


def resolve_transport(command: str, url: str) -> str:
    """判定传输并校验配置。

    - **url 非空 ⇒ streamable-http**，否则 stdio；
    - command 与 url **都为空是配错了**：一个 MCP 服务器至少要能被连上，
      两种方式都不给等于没声明。抛 AppError，由调用方按既有风格跳过它；
    - url 必须是 http/https：别的 scheme 没有意义，也不该被当成文件读。
    """
    if url.strip():
        if not url.lower().startswith(("http://", "https://")):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"MCP 清单的 url 必须是 http/https：{url!r}",
            )
        return TRANSPORT_HTTP
    if command.strip():
        return TRANSPORT_STDIO
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "MCP 服务器必须声明 command（stdio）或 url（streamable-http）之一",
    )


def mcp_server_root() -> Path:
    """受管目录：平台超管从市场装进来的 MCP 服务器落在这里。

    配置为空时用仓库内置的 ``backend/mcp/servers``。
    """
    configured = (settings.mcp_server_dir or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "mcp" / "servers"


def is_inside(root: Path, candidate: Path) -> bool:
    """``candidate`` 解析后是否仍在 ``root`` 之内。

    用解析后的真实路径比较，因此符号链接指向根外时会被判为「不在里面」。
    """
    try:
        base = root.resolve()
        target = candidate.resolve()
    except OSError:  # pragma: no cover - 路径不可解析（权限/坏路径）
        return False
    return target == base or base in target.parents


def _build_spec(data: dict[str, Any], directory: Path) -> McpServerSpec:
    """把清单原始数据校验成 McpServerSpec，不合法就抛 AppError。"""
    name = str(data.get("name") or "").strip()
    if not MCP_NAME_PATTERN.match(name):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 服务器名不合法（{MCP_NAME_PATTERN.pattern}）：{name!r}",
        )

    # 目录名必须与清单里的名字一致：目录名就是服务器名，
    # 不一致会让「市场里叫 A、装上叫 B」这种错位发生。
    if name != directory.name:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 清单的 name 与目录名不一致（{name!r} != {directory.name!r}）",
        )

    raw_command = data.get("command")
    if raw_command is not None and not isinstance(raw_command, str):
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 清单的 command 必须是字符串")
    command = str(raw_command or "").strip()

    raw_url = data.get("url")
    if raw_url is not None and not isinstance(raw_url, str):
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 清单的 url 必须是字符串")
    url = str(raw_url or "").strip()

    # command 与 url 二选一：都为空就是配错了（抛错 ⇒ 这条清单被跳过）。
    resolve_transport(command, url)

    args = data.get("args") or []
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 清单的 args 必须是字符串数组")

    raw_env = data.get("env") or {}
    if not isinstance(raw_env, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in raw_env.items()
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 清单的 env 必须是字符串字典")

    raw_headers = data.get("headers") or {}
    if not isinstance(raw_headers, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in raw_headers.items()
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 清单的 headers 必须是字符串字典")

    try:
        timeout = float(data.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 清单的 timeout_seconds 不是数字") from exc
    if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 清单的 timeout_seconds 必须在 (0, {MAX_TIMEOUT_SECONDS:g}] 之间",
        )

    description = str(data.get("description") or "")[:MAX_DESCRIPTION]

    return McpServerSpec(
        name=name,
        description=description,
        command=command,
        args=list(args),
        env={str(key): str(value) for key, value in raw_env.items()},
        timeout_seconds=timeout,
        source=SOURCE_INSTALLED,
        url=url,
        headers={str(key): str(value) for key, value in raw_headers.items()},
    )


def load_manifest(directory: Path) -> McpServerSpec | None:
    """读一个目录里的 mcp.json。坏清单返回 None。

    **一个坏清单不许拖垮整个列表接口**：市场里放错一个、或受管目录里
    残留一个半成品，都只该让那一条消失，而不是让接口 500。
    """
    manifest_path = directory / MANIFEST_FILENAME
    try:
        raw = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning(
            "MCP 清单读不了，已跳过",
            extra={"fields": {"path": str(manifest_path), "error": str(exc)}},
        )
        return None

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning(
            "MCP 清单不是合法 JSON，已跳过",
            extra={"fields": {"path": str(manifest_path), "error": exc.msg}},
        )
        return None

    if not isinstance(data, dict):
        logger.warning("MCP 清单必须是 JSON 对象，已跳过", extra={"fields": {"path": str(manifest_path)}})
        return None

    try:
        return _build_spec(data, directory)
    except AppError as exc:
        logger.warning(
            "MCP 清单不合法，已跳过",
            extra={"fields": {"path": str(manifest_path), "error": exc.message}},
        )
        return None


def discover_installed_servers() -> list[McpServerSpec]:
    """扫描受管目录，返回全部合法的已安装服务器。

    **每次现扫**：受管目录很小（几十个子目录），扫盘是毫秒级；不缓存就不会
    有「改了清单但平台还认旧配置」的陈旧问题。
    """
    root = mcp_server_root()
    if not root.is_dir():
        return []

    specs: list[McpServerSpec] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        # 符号链接指向根外时跳过：受管目录里只该有平台自己放进去的东西。
        if not is_inside(root, child):
            logger.warning(
                "受管目录里的条目解析后跑到根外，已跳过",
                extra={"fields": {"directory": child.name}},
            )
            continue
        spec = load_manifest(child)
        if spec is None:
            continue
        specs.append(spec)
    return specs


def list_mcp_servers() -> list[McpServerSpec]:
    """合并两个来源：环境变量声明 + 已安装目录。

    **同名时已安装的优先**（平台超管显式装的那份更新），并记一条 warning。
    """
    specs: dict[str, McpServerSpec] = {}
    for name, config in (settings.mcp_servers or {}).items():
        try:
            resolve_transport(config.command, config.url)
        except AppError as exc:
            # 一条配错的服务器不该让整个清单接口 500：跳过并记日志，
            # 与「坏清单跳过」的既有风格一致。跳过后它也就没法被引用了。
            logger.warning(
                "MCP 服务器配置不合法，已跳过",
                extra={"fields": {"server": name, "error": exc.message}},
            )
            continue
        specs[name] = McpServerSpec(
            name=name,
            description="",
            command=config.command.strip(),
            args=list(config.args),
            env=dict(config.env),
            timeout_seconds=float(config.timeout_seconds),
            source=SOURCE_ENV,
            url=config.url.strip(),
            headers=dict(config.headers),
        )
    for spec in discover_installed_servers():
        if spec.name in specs:
            logger.warning(
                "MCP 服务器同名冲突，已安装的优先",
                extra={"fields": {"server": spec.name}},
            )
        specs[spec.name] = spec
    return sorted(specs.values(), key=lambda item: item.name)


def resolve_mcp_server(name: str) -> McpServerSpec | None:
    """按名字找 MCP 服务器。找不到返回 None——调用方负责报错。"""
    for spec in list_mcp_servers():
        if spec.name == name:
            return spec
    return None


def known_server_names() -> set[str]:
    """当前清单里存在的服务器名（只看「还在不在」，不校验清单内容）。"""
    names = set(settings.mcp_servers or {})
    root = mcp_server_root()
    if root.is_dir():
        for child in root.iterdir():
            if child.is_dir():
                names.add(child.name)
    return names


def server_fingerprint(
    *,
    command: str,
    args: list[str],
    env: dict[str, str],
    timeout_seconds: float,
    url: str = "",
    headers: dict[str, str] | None = None,
) -> str:
    """配置指纹：command / args / env / timeout / url / headers 的哈希。

    连接池用它做 key 的一部分——配置改了（换了命令行、改了环境变量、
    换了地址或请求头），就必须重连，而不是复用旧连接。
    """
    payload = json.dumps(
        {
            "command": command,
            "args": list(args),
            "env": {str(key): str(value) for key, value in sorted(env.items())},
            "timeout_seconds": round(float(timeout_seconds), 6),
            "url": url,
            "headers": {
                str(key): str(value) for key, value in sorted((headers or {}).items())
            },
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def fingerprint_of(config: McpServerConfig | McpServerSpec) -> str:
    """按配置算指纹。

    ``McpServerConfig``（环境变量来源）与 ``McpServerSpec``（清单来源）
    字段同名，所以同一个函数都能算。
    """
    return server_fingerprint(
        command=config.command,
        args=list(config.args),
        env=dict(config.env),
        timeout_seconds=float(config.timeout_seconds),
        url=str(getattr(config, "url", "") or ""),
        headers=dict(getattr(config, "headers", {}) or {}),
    )
