"""MCP 服务器市场：运维投放的服务器目录，加上发现、安装、卸载。

**信任模型是本模块唯一需要认真读的部分。**

一条 ``mcp.json`` 里的 ``command`` 就是**一次任意进程启动**——把服务器装进
受管目录，等于把任意代码放到宿主上跑。所以这里把权限拆成两半：

- **浏览市场**（列出条目）是只读的，任何有 ``read`` 的人都能看。
  市场里放什么、谁写的，不影响看的人能不能执行它。
- **安装 / 卸载**只给**平台超管**（``principal.platform_admin`` 且角色是
  admin），不是给租户管理员。租户管理员有 ``write:tools``，但那是
  「注册工具」的权限，不该顺带变成宿主级代码执行。

这与 `app/services/integrations/plugin_market.py` 是同一条论证。

**市场包上传（zip）也在本模块里，但只给平台超管。** 上传可执行包需要
审核流程（签名、来源、静态扫描），所以这里的口径是「投放」与「执行」分开：
上传只是把包放进市场目录，**不会**让它跑起来；真正把它装进受管目录是
另一次操作（``install``），那一步同样是平台超管专用。

市场本身是**目录**而不是数据库：市场的真相是「运维投放了哪些服务器」，
放在文件系统里最省心，也让「市场条目 == 受管目录里的一个子目录」这件事
一眼可见。
"""

from __future__ import annotations

import io
import json
import logging
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.artifacts.service import safe_relative_path
from app.services.integrations.mcp_servers import (
    MANIFEST_FILENAME,
    MCP_NAME_PATTERN,
    TRANSPORT_HTTP,
    McpServerSpec,
    discover_installed_servers,
    is_inside,
    load_manifest,
    mcp_server_root,
)

logger = logging.getLogger(__name__)

# 投放的市场包上限。MCP 服务器包是「启动配置 + 可选代码」，不该是几个 G。
MAX_MARKET_PACKAGE_BYTES = 32 * 1024 * 1024
# 单个包里最多多少个文件。防解压炸弹（几万个空文件）。
MAX_MARKET_PACKAGE_FILES = 500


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
    # streamable-http 的地址与请求头（请求头是凭据，列表接口只给名）
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def transport(self) -> str:
        """传输类型：**url 非空 ⇒ streamable-http，否则 stdio**。"""
        return TRANSPORT_HTTP if self.url.strip() else "stdio"

    def to_read(self) -> dict[str, Any]:
        """给 DTO 用的字典。

        **只给环境变量与请求头的名，不给值**：值是凭据。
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
            "installed": self.installed,
        }


def market_root() -> Path:
    """市场根目录。配置为空时用仓库内置的 ``backend/market/mcp``。"""
    configured = (settings.mcp_market_dir or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "market" / "mcp"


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
                url=spec.url,
                headers=dict(spec.headers),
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


# ---------------------------------------------------------------------------
# 市场包上传（zip）
# ---------------------------------------------------------------------------


def publish_package(data: bytes, filename: str = "") -> McpMarketEntry:
    """把一个 zip MCP 服务器包放进市场目录。

    只接受 zip，且逐个成员校验路径——``zipfile.extractall`` 的 zip-slip
    漏洞会把 ``../../`` 写到市场目录外面去。

    **投放不等于执行**：包进了市场只是「市场里多了一条」，服务器还没被装进
    受管目录，更没被启动过。
    """
    if not data:
        raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 服务器包为空", status_code=422)
    if len(data) > MAX_MARKET_PACKAGE_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 服务器包超过体积上限（{MAX_MARKET_PACKAGE_BYTES // (1024 * 1024)} MB）",
            status_code=413,
        )

    with tempfile.TemporaryDirectory(prefix="mcp-market-") as tmp:
        staging = Path(tmp)
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                _extract_members(archive, staging)
        except zipfile.BadZipFile as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "MCP 服务器包不是合法的 zip 文件", status_code=422
            ) from exc

        entry_dir = _locate_entry(staging)
        # 目录名以清单里的 name 为准：包里的目录名可以随便起，
        # 但装进市场后「目录名 == 服务器名」这条规则必须成立。
        name = _manifest_name(entry_dir)

        root = market_root()
        root.mkdir(parents=True, exist_ok=True)
        target = root / name
        if not is_inside(root, target):
            raise AppError(ErrorCode.VALIDATION_ERROR, "MCP 服务器名不合法", status_code=422)
        if target.exists() or target.is_symlink():
            raise AppError(
                ErrorCode.CONFLICT, f"市场里已经有 MCP 服务器 {name}", status_code=409
            )
        shutil.copytree(entry_dir, target)

    # 装进市场之后再按「受管目录」的规则读一遍：读不出来说明清单本身有问题，
    # 这时候要回滚，不能留一个「列表里看不见但占着目录名」的半成品。
    spec = load_manifest(target)
    if spec is None:
        shutil.rmtree(target, ignore_errors=True)
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "MCP 服务器包里的 mcp.json 不合法，已回滚",
            status_code=422,
        )

    logger.info(
        "已发布 MCP 服务器包",
        extra={"fields": {"server": name, "filename": filename}},
    )
    entry = find_market_entry(name)
    if entry is None:  # pragma: no cover - 刚发布却找不到，说明有并发删除
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有 MCP 服务器 {name}", status_code=404)
    return entry


def _manifest_name(entry_dir: Path) -> str:
    """从暂存目录里读出 mcp.json 声明的服务器名。"""
    manifest_path = entry_dir / MANIFEST_FILENAME
    try:
        raw = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "MCP 服务器包里的 mcp.json 读不出来", status_code=422
        ) from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "MCP 服务器包里的 mcp.json 不是合法 JSON",
            status_code=422,
        ) from exc
    if not isinstance(data, dict):
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "MCP 服务器包里的 mcp.json 必须是 JSON 对象", status_code=422
        )
    return _validate_name(str(data.get("name") or "").strip())


def _locate_entry(staging: Path) -> Path:
    """找到包里装着 mcp.json 的那一层目录。"""
    if (staging / MANIFEST_FILENAME).is_file():
        return staging
    for directory in sorted(staging.iterdir()):
        if directory.is_dir() and (directory / MANIFEST_FILENAME).is_file():
            return directory
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "MCP 服务器包里没有 mcp.json（包根目录或它的一层子目录里应当有）",
        status_code=422,
    )


def _extract_members(archive: zipfile.ZipFile, destination: Path) -> None:
    """把 zip 成员解到 destination，逐个校验路径与体积。"""
    members = archive.infolist()
    if len(members) > MAX_MARKET_PACKAGE_FILES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"MCP 服务器包里的文件数超过上限（{MAX_MARKET_PACKAGE_FILES}）",
            status_code=413,
        )

    total = 0
    for member in members:
        if member.is_dir():
            continue
        relative = safe_relative_path(member.filename)
        if relative is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"MCP 服务器包里包含非法路径：{member.filename}",
                status_code=422,
            )
        # 符号链接在 zip 里是「内容是路径的普通文件」，解出来就是个链接，
        # 指向市场目录之外——直接拒绝。
        if member.create_system == 3 and (member.external_attr >> 16) & 0o170000 == 0o120000:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"MCP 服务器包里不允许符号链接：{member.filename}",
                status_code=422,
            )
        total += member.file_size
        if total > MAX_MARKET_PACKAGE_BYTES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"MCP 服务器包解压后超过体积上限（{MAX_MARKET_PACKAGE_BYTES // (1024 * 1024)} MB）",
                status_code=413,
            )
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, target.open("wb") as sink:
            shutil.copyfileobj(source, sink)
