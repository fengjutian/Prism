"""统一 ``prism`` 命令入口。"""

from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path

from . import cli as remote_cli
from .client import Client
from .lifecycle import (
    backend_command,
    backup_sqlite,
    doctor,
    frontend_command,
    git_update,
    init_config,
    load_config,
)

_REMOTE_ALIASES = {
    "agent": "agents",
    "connector": "connectors",
    "model": "models",
    "skill": "skills",
    "workflows": "workflow",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="prism", description="Prism Agent OS 统一控制台")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="初始化 ~/.prism 配置和数据目录")
    init.add_argument("--source", help="源码仓库目录")
    init.add_argument("--host", default="127.0.0.1")
    init.add_argument("--port", type=int, default=8000)
    init.add_argument("--frontend-port", type=int, default=5173)
    init.add_argument("--force", action="store_true")

    run = commands.add_parser("run", help="启动 Prism")
    run.add_argument("--backend-only", action="store_true")
    run.add_argument("--reload", action="store_true")

    commands.add_parser("doctor", help="检查配置、依赖、数据库和服务状态")

    backup = commands.add_parser("backup", help="创建本地数据库一致性备份")
    backup.add_argument("action", nargs="?", default="create", choices=("create",))

    update = commands.add_parser("update", help="检查或安装源码更新")
    update.add_argument("--apply", action="store_true", help="备份后执行 git pull --ff-only")

    service = commands.add_parser("service", help="管理后台服务")
    service.add_argument("action", choices=("install", "start", "stop", "restart", "status"))
    service.add_argument("--dry-run", action="store_true")
    return parser


def _run_processes(*, backend_only: bool, reload: bool) -> int:
    config = load_config()
    backend, backend_cwd, backend_env = backend_command(config, reload=reload)
    processes = [subprocess.Popen(backend, cwd=backend_cwd, env=backend_env)]
    try:
        if not backend_only:
            frontend, frontend_cwd, frontend_env = frontend_command(config)
            processes.append(subprocess.Popen(frontend, cwd=frontend_cwd, env=frontend_env))
        return processes[0].wait()
    except KeyboardInterrupt:
        return 130
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def _service_command(action: str, *, materialize: bool = True) -> list[str]:
    if sys.platform == "win32":
        if action == "install":
            command = f'"{sys.executable}" -m agent_platform.prism_cli run --backend-only'
            return [
                "schtasks.exe",
                "/Create",
                "/SC",
                "ONSTART",
                "/TN",
                "PrismAgentOS",
                "/TR",
                command,
                "/F",
            ]
        mapped = {"start": "/Run", "stop": "/End", "restart": "/Run", "status": "/Query"}
        return ["schtasks.exe", mapped[action], "/TN", "PrismAgentOS"]
    if sys.platform == "darwin":
        label = "cloud.prism.agent-os"
        path = Path.home() / "Library/LaunchAgents" / f"{label}.plist"
        if action == "install":
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as stream:
                plistlib.dump(
                    {
                        "Label": label,
                        "ProgramArguments": [
                            sys.executable,
                            "-m",
                            "agent_platform.prism_cli",
                            "run",
                            "--backend-only",
                        ],
                        "RunAtLoad": True,
                        "KeepAlive": True,
                        "StandardOutPath": str(Path.home() / ".prism/logs/service.log"),
                        "StandardErrorPath": str(Path.home() / ".prism/logs/service-error.log"),
                    },
                    stream,
                )
        mapped = {
            "install": ["bootstrap", f"gui/{os.getuid()}", str(path)],
            "start": ["kickstart", "-k", f"gui/{os.getuid()}/{label}"],
            "stop": ["kill", "SIGTERM", f"gui/{os.getuid()}/{label}"],
            "restart": ["kickstart", "-k", f"gui/{os.getuid()}/{label}"],
            "status": ["print", f"gui/{os.getuid()}/{label}"],
        }
        return ["launchctl", *mapped[action]]
    if action == "install" and materialize:
        path = Path.home() / ".config/systemd/user/prism.service"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(
                (
                    "[Unit]",
                    "Description=Prism Agent OS",
                    "After=network-online.target",
                    "",
                    "[Service]",
                    f'ExecStart={sys.executable} -m agent_platform.prism_cli run --backend-only',
                    "Restart=on-failure",
                    "RestartSec=3",
                    "",
                    "[Install]",
                    "WantedBy=default.target",
                    "",
                )
            ),
            encoding="utf-8",
        )
    mapped = {"install": "enable", "start": "start", "stop": "stop", "restart": "restart", "status": "status"}
    command = ["systemctl", "--user", mapped[action], "prism.service"]
    if action == "install" and materialize:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    return command


def run(argv: list[str], *, out=print) -> int:
    if argv and argv[0] not in {"init", "run", "doctor", "backup", "update", "service"}:
        delegated = [_REMOTE_ALIASES.get(argv[0], argv[0]), *argv[1:]]
        try:
            config = load_config()
            return remote_cli.run(delegated, client=Client(config.api_url, config.api_key), out=out)
        except (FileNotFoundError, ValueError):
            return remote_cli.run(delegated, out=out)
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            config, path = init_config(
                source_root=args.source,
                host=args.host,
                port=args.port,
                frontend_port=args.frontend_port,
                force=args.force,
            )
            out(f"initialized: {path}")
            out(f"api: {config.api_url}")
            return 0
        if args.command == "run":
            return _run_processes(backend_only=args.backend_only, reload=args.reload)
        if args.command == "doctor":
            try:
                config = load_config()
            except (FileNotFoundError, ValueError):
                config = None
            checks = doctor(config)
            for name, ok, detail in checks:
                out(f"{'OK' if ok else 'FAIL'}  {name:<10} {detail}")
            return 0 if all(ok for _, ok, _ in checks) else 1
        if args.command == "backup":
            target = backup_sqlite(load_config())
            out(str(target) if target else "没有可备份的本地 SQLite 数据库")
            return 0
        if args.command == "update":
            local, remote = git_update(load_config(), apply=args.apply)
            out("up-to-date" if local == remote else f"update available: {local[:8]} -> {remote[:8]}")
            return 0
        command = _service_command(args.action, materialize=not args.dry_run)
        out(" ".join(command))
        if args.dry_run:
            return 0
        return subprocess.run(command, check=False).returncode
    except (FileNotFoundError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
