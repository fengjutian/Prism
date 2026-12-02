"""MCP 服务器市场：运维投放的服务器目录，加上发现、安装、卸载。

**信任模型是本模块唯一需要认真读的部分。**

一条 ``mcp.json`` 里的 ``command`` 就是**一次任意进程启动**——把服务器装进
受管目录，等于把任意代码放到宿主上跑。所以这里把权限拆成两半：

- **浏览市场**（列出条目）是只读的，任何有 ``read`` 的人都能看。
  市场里放什么、谁写的，不影响看的人能不能执行它。
- **安装 / 卸载**只给**平台超管**（``principal.platform_admin`` 且角色是
  admin），不是给租户管理员。租户管理员有 ``write:tools``，但那是
  「注册工具」的权限，不该顺带变成宿主级代码执行。

这与 `app/services/plugin_market.py` 是同一条论证。

**本批次刻意不做 zip 上传接口。** MCP 服务器是「启动配置 + 可选代码」，
通过 API 上传可执行包需要单独的审核流程（签名、来源、静态扫描），
本批次只做运维维护的目录市场：真相是「运维放了哪些包」。

市场本身是**目录**而不是数据库：市场的真相是「运维投放了哪些服务器」，
放在文件系统里最省心，也让「市场条目 == 受管目录里的一个子目录」这件事
一眼可见。
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.mcp_servers import (
    MCP_NAME_PATTERN,
    McpServerSpec,
    discover_installed_servers,
    is_inside,
    load_manifest,
    mcp_server_root,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class McpMarketEntry:
    """市场里的一个 MCP 服务器条目。"""

    name: str
    description: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    timeout_seconds: float = 10.0
    # 是不是已经装进受管目录了
    installed: bool = False
    # 条目所在目录。**不进 to_read**——那是给前端的，路径不该外泄。
    directory: Path | None = None

    def to_read(self) -> dict[str, Any]:
        """给 DTO 用的字典。**只给环境变量的名，不给值**：值是凭据。"""
        return {
            "name": self.name,
            "description": self.description,
            "command": self.command,
            "args": list(self.args),
            "env_keys": sorted(self.env),
            "timeout_seconds": self.timeout_seconds,
            "installed": self.installed,
        }


def market_root() -> Path:
    """市场根目录。配置为空时用仓库内置的 ``backend/market/mcp``。"""
    configured = (settings.mcp_market_dir or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[2] / "market" / "mcp"


def _validate_name(name: str) -> str:
    """服务器名同时是目录名，必须是安全的路径段。

    ".."、"../x"、"a/b" 一律拒绝——安装与卸载都靠它挡住路径穿越。
    """
    if not MCP_NAME_PATTERN.match(name or ""):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 服务器名不合法（{MCP_NAME_PATTERN.pattern}）：{name!r}",
            status_code=422,
        )
    return name


def discover_market() -> list[McpMarketEntry]:
    """列出市场条目。

    坏条目（清单非法、目录名与清单里的名字不一致、符号链接指向市场根外）
    直接跳过并记日志——市场里放错一个不该让整个市场打不开。
    """
    root = market_root()
    if not root.is_dir():
        return []

    installed = {spec.name for spec in discover_installed_servers()}
    entries: list[McpMarketEntry] = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        # 符号链接指向市场根外时跳过：拷贝源必须在市场根内，
        # 否则「装一个服务器」就能把根外的任意目录复制进受管目录。
        if not is_inside(root, directory):
            logger.warning(
                "市场条目解析后跑到市场根外，已跳过",
                extra={"fields": {"directory": directory.name}},
            )
            continue
        spec = load_manifest(directory)
        if spec is None:
            continue
        entries.append(
            McpMarketEntry(
                name=spec.name,
                description=spec.description,
                command=spec.command,
                args=list(spec.args),
                env=dict(spec.env),
                timeout_seconds=spec.timeout_seconds,
                installed=spec.name in installed,
                directory=directory,
            )
        )
    return entries


def find_market_entry(name: str) -> McpMarketEntry | None:
    """按名字找一个市场条目。"""
    for entry in discover_market():
        if entry.name == name:
            return entry
    return None


def install(name: str) -> McpServerSpec:
    """把市场条目复制进受管目录。

    复制而不是软链：受管目录是**执行**目录，软链会让「条目被删了但
    服务器还注册着」这种状态变得无法察觉。
    """
    _validate_name(name)
    entry = find_market_entry(name)
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有 MCP 服务器 {name}", status_code=404)

    root = mcp_server_root()
    root.mkdir(parents=True, exist_ok=True)
    target = root / name
    # 目标也必须在受管根内（名字合法只是第一道）。
    if not is_inside(root, target):
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 服务器名不合法", status_code=422)
    if target.exists() or target.is_symlink():
        raise AppError(
            ErrorCode.CONFLICT, f"MCP 服务器 {name} 已经装在受管目录里", status_code=409
        )

    source = entry.directory
    if source is None:  # pragma: no cover - discover_market 一定会填目录
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有 MCP 服务器 {name}", status_code=404)
    shutil.copytree(source, target)
    spec = load_manifest(target)
    if spec is None:  # pragma: no cover - 刚复制完就读不出来，说明清单本身有问题
        shutil.rmtree(target, ignore_errors=True)
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 服务器 {name} 的清单装上后读不出来，已回滚",
            status_code=422,
        )
    logger.info("已从市场安装 MCP 服务器", extra={"fields": {"server": name}})
    return spec


def uninstall(name: str) -> None:
    """从受管目录移除一个已安装的 MCP 服务器。

    **只允许删「已安装」来源的**：环境变量声明的服务器是运维用
    ``MCP_SERVERS`` 声明的，删受管目录对它没有任何意义——那种情况直接
    拒绝并说清楚原因，而不是假装卸载成功。
    """
    _validate_name(name)
    root = mcp_server_root()
    target = root / name

    if not target.exists() and not target.is_symlink():
        if name in (settings.mcp_servers or {}):
            raise AppError(
                ErrorCode.CONFLICT,
                f"MCP 服务器 {name} 由 MCP_SERVERS 环境变量声明，不在受管目录里，不可卸载",
                status_code=409,
            )
        raise AppError(
            ErrorCode.NOT_FOUND, f"MCP 服务器 {name} 不在受管目录里", status_code=404
        )

    if not is_inside(root, target):
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 服务器名不合法", status_code=422)

    if target.is_symlink() or not target.is_dir():
        # 符号链接或普通文件：删链接本身，别顺着它删到别处去。
        target.unlink()
    else:
        shutil.rmtree(target)
    logger.info("已卸载 MCP 服务器", extra={"fields": {"server": name}})
