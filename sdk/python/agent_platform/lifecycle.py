"""Prism 本地生命周期：配置、启动、服务管理、更新与诊断。

只依赖标准库，既能从源码仓库运行，也能作为 ``agent-platform-sdk`` 的
``prism`` console script 安装。远程资源命令仍由 :mod:`agent_platform.cli`
负责，本模块不复制 API 业务逻辑。
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def prism_home() -> Path:
    return Path(os.environ.get("PRISM_HOME") or Path.home() / ".prism").expanduser().resolve()


def _looks_like_source(path: Path) -> bool:
    return (path / "backend" / "app" / "main.py").is_file() and (path / "frontend" / "package.json").is_file()


def discover_source_root(explicit: str | Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("PRISM_SOURCE"):
        candidates.append(Path(os.environ["PRISM_SOURCE"]))
    candidates.extend([Path.cwd(), *Path.cwd().parents])
    module_path = Path(__file__).resolve()
    candidates.extend(module_path.parents)
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.expanduser().resolve()
        if resolved not in seen and _looks_like_source(resolved):
            return resolved
        seen.add(resolved)
    return None


@dataclass(slots=True)
class PrismConfig:
    source_root: str
    host: str = "127.0.0.1"
    port: int = 8000
    frontend_port: int = 5173
    database_url: str = ""
    api_key: str = ""

    @property
    def api_url(self) -> str:
        return f"http://{self.host}:{self.port}/api/v1"


def config_path(home: Path | None = None) -> Path:
    return (home or prism_home()) / "config.json"


def load_config(home: Path | None = None) -> PrismConfig:
    path = config_path(home)
    if not path.is_file():
        raise FileNotFoundError(f"尚未初始化：请先运行 prism init（缺少 {path}）")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"配置文件不是 JSON 对象：{path}")
    return PrismConfig(**{key: payload[key] for key in PrismConfig.__dataclass_fields__ if key in payload})


def init_config(
    *,
    source_root: str | Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8000,
    frontend_port: int = 5173,
    force: bool = False,
) -> tuple[PrismConfig, Path]:
    home = prism_home()
    path = config_path(home)
    if path.exists() and not force:
        return load_config(home), path
    source = discover_source_root(source_root)
    if source is None:
        raise ValueError("找不到 Prism 源码目录；请用 --source 指定包含 backend/ 与 frontend/ 的目录")
    data = home / "data"
    for directory in (data, home / "backups", home / "logs", home / "run"):
        directory.mkdir(parents=True, exist_ok=True)
    config = PrismConfig(
        source_root=str(source),
        host=host,
        port=port,
        frontend_port=frontend_port,
        database_url=f"sqlite:///{(data / 'prism.db').as_posix()}",
        api_key="oak_" + secrets.token_urlsafe(32),
    )
    _atomic_json(path, asdict(config))
    return config, path


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    pending = Path(raw)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def runtime_env(config: PrismConfig) -> dict[str, str]:
    return {
        **os.environ,
        "DATABASE_URL": config.database_url,
        "BOOTSTRAP_ADMIN_API_KEY": config.api_key,
        "CORS_ORIGINS": f"http://{config.host}:{config.frontend_port}",
        "PRISM_HOME": str(prism_home()),
    }


def backend_command(config: PrismConfig, *, reload: bool = False) -> tuple[list[str], Path, dict[str, str]]:
    source = Path(config.source_root)
    python = source / "backend" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    executable = str(python if python.is_file() else Path(sys.executable))
    command = [
        executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        config.host,
        "--port",
        str(config.port),
    ]
    if reload:
        command.append("--reload")
    return command, source / "backend", runtime_env(config)


def frontend_command(config: PrismConfig) -> tuple[list[str], Path, dict[str, str]]:
    npm = shutil.which("npm")
    if not npm:
        raise FileNotFoundError("找不到 npm；使用 --backend-only 或安装 Node.js")
    source = Path(config.source_root)
    env = {**os.environ, "VITE_API_BASE_URL": config.api_url}
    command = [npm, "run", "dev", "--", "--host", config.host, "--port", str(config.frontend_port)]
    return command, source / "frontend", env


def backup_sqlite(config: PrismConfig, *, reason: str = "manual") -> Path | None:
    prefix = "sqlite:///"
    if not config.database_url.startswith(prefix):
        return None
    source = Path(config.database_url[len(prefix) :])
    if not source.is_file() or not source.stat().st_size:
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = prism_home() / "backups" / f"prism-{reason}-{stamp}.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source) as current, sqlite3.connect(target) as backup:
        current.backup(backup)
    return target


def doctor(config: PrismConfig | None) -> list[tuple[str, bool, str]]:
    checks: list[tuple[str, bool, str]] = []
    checks.append(("python", sys.version_info >= (3, 12), sys.version.split()[0]))
    checks.append(("git", shutil.which("git") is not None, shutil.which("git") or "未安装"))
    checks.append(("node", shutil.which("node") is not None, shutil.which("node") or "未安装"))
    checks.append(("npm", shutil.which("npm") is not None, shutil.which("npm") or "未安装"))
    if config is None:
        checks.append(("config", False, f"缺少 {config_path()}"))
        return checks
    source = Path(config.source_root)
    checks.append(("source", _looks_like_source(source), str(source)))
    try:
        request = urllib.request.Request(f"http://{config.host}:{config.port}/health")
        with urllib.request.urlopen(request, timeout=2) as response:  # noqa: S310 - 用户本机配置
            healthy = response.status == 200
        checks.append(("server", healthy, f"http://{config.host}:{config.port}"))
    except (OSError, urllib.error.URLError):
        checks.append(("server", False, "未运行或不可访问"))
    if config.database_url.startswith("sqlite:///"):
        db = Path(config.database_url[len("sqlite:///") :])
        writable = os.access(db if db.exists() else db.parent, os.W_OK)
        checks.append(("database", writable, str(db)))
    else:
        checks.append(("database", True, "外部数据库；连通性由服务端检查"))
    return checks


def git_update(config: PrismConfig, *, apply: bool) -> tuple[str, str]:
    source = Path(config.source_root)
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=source, check=True, capture_output=True, text=True
    ).stdout
    if status.strip() and apply:
        raise RuntimeError("工作区有未提交修改，拒绝更新；请先提交或暂存到其他位置")
    subprocess.run(["git", "fetch", "--prune", "origin"], cwd=source, check=True)
    local = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=source, check=True, capture_output=True, text=True
    ).stdout.strip()
    remote = subprocess.run(
        ["git", "rev-parse", "@{u}"], cwd=source, check=True, capture_output=True, text=True
    ).stdout.strip()
    if apply and local != remote:
        backup_sqlite(config, reason="before-update")
        subprocess.run(["git", "pull", "--ff-only"], cwd=source, check=True)
    return local, remote
