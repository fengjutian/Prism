#!/usr/bin/env python3
"""Real Linux E2E: agent-executor + bwrap + egress proxy + per-job rules.

The script is deliberately standard-library only. It imports the egress proxy
module directly (that module is also standard-library only), starts a local
upstream HTTP server, launches the real executor binary with a fake
``systemd-run``, and checks:

* an allowlisted upstream is reachable through the sandbox's socat relay;
* a non-allowlisted IP is denied and appears in the executor result;
* the proxy event log records the authenticated job id.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.execution.egress_proxy import EgressProxy, ProxyConfig  # noqa: E402


class UpstreamHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = b"upstream-ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


def find_executor() -> Path | None:
    candidates: list[Path] = []
    configured = os.environ.get("AGENT_EXECUTOR_BIN", "").strip()
    if configured:
        candidates.append(Path(configured))
    candidates.extend(
        [
            ROOT / "rust-executor" / "target" / "debug" / "agent-executor",
            ROOT / "target" / "debug" / "agent-executor",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def fake_systemd_run(path: Path) -> None:
    path.write_text(
        """#!/bin/sh
while [ "$#" -gt 0 ]; do
    case "$1" in
        --) shift; break ;;
        -p|--property) shift 2 ;;
        *) shift ;;
    esac
done
exec "$@"
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def request_payload(
    *,
    workspace: Path,
    input_file: Path,
    proxy_port: int,
    upstream_port: int,
    job_id: str,
) -> dict[str, object]:
    probe = f"""
import urllib.request

print(open("/workspace/input.txt", encoding="utf-8").read().strip())
with urllib.request.urlopen("http://127.0.0.1:{upstream_port}/ok", timeout=5) as response:
    print(response.read().decode().strip())
try:
    urllib.request.urlopen("http://192.0.2.1:443/denied", timeout=5)
except Exception as exc:
    print(type(exc).__name__)
else:
    print("unexpectedly-allowed")
"""
    (workspace / "probe.py").write_text(probe, encoding="utf-8")
    return {
        "schema_version": "2",
        "job_id": job_id,
        "tool": "run_shell",
        "image": "python:3.12-slim",
        "argv": ["/usr/bin/python3", "/workspace/probe.py"],
        "workspace_dir": str(workspace),
        "timeout_seconds": 30,
        "memory_mb": 128,
        "cpus": 1.0,
        "pids_limit": 64,
        "max_output_bytes": 65536,
        "inputs": [{"source": str(input_file), "target": "input.txt"}],
        "network": {
            "mode": "allowlist",
            "allowlist": ["127.0.0.0/8"],
            "proxy": f"http://127.0.0.1:{proxy_port}",
        },
        "egress_network": "agent-executor-egress",
        "sandbox": {"backend": "bwrap"},
    }


def parse_result(stdout: str) -> dict[str, object]:
    result: dict[str, object] = {}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        with contextlib.suppress(json.JSONDecodeError):
            value = json.loads(line)
            if isinstance(value, dict) and "status" in value:
                result = value
    return result


async def run() -> int:
    executor = find_executor()
    if sys.platform != "linux":
        print("skip: Linux bwrap E2E requires Linux")
        return 0
    if executor is None:
        print("error: agent-executor binary not found; set AGENT_EXECUTOR_BIN")
        return 1
    for program in ("bwrap", "socat"):
        if shutil.which(program) is None:
            print(f"error: {program} is required")
            return 1
    if not Path("/usr/bin/python3").exists():
        print("error: /usr/bin/python3 is required inside bwrap")
        return 1

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
    upstream_port = upstream.server_address[1]
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()

    with tempfile.TemporaryDirectory(prefix="prism-e2e-bwrap-") as raw_root:
        root = Path(raw_root)
        workspace = root / "workspace"
        workspace.mkdir()
        input_file = root / "input.txt"
        input_file.write_text("input-ok\n", encoding="utf-8")
        rules_dir = root / "rules"
        rules_dir.mkdir()
        event_log = root / "events.jsonl"
        event_log.write_text("", encoding="utf-8")
        socket_path = root / "egress.sock"
        fake_runner = root / "systemd-run"
        fake_systemd_run(fake_runner)

        job_id = "job-e2e"
        token = "e2e-secret"
        (rules_dir / f"{job_id}.rules").write_text("127.0.0.0/8\n", encoding="utf-8")

        config = ProxyConfig(
            allowlist="127.0.0.0/8",
            bind="127.0.0.1",
            port=0,
            unix_socket=str(socket_path),
            allowed_ports=frozenset({80, upstream_port}),
            auth_token=token,
            event_log=str(event_log),
            rules_dir=str(rules_dir),
        )
        proxy = EgressProxy(config)
        tcp_server = await proxy.start()
        unix_server = await proxy.start_unix()
        try:
            sockets = tcp_server.sockets
            proxy_port = sockets[0].getsockname()[1] if sockets else 3128
            payload = request_payload(
                workspace=workspace,
                input_file=input_file,
                proxy_port=proxy_port,
                upstream_port=upstream_port,
                job_id=job_id,
            )
            env = os.environ.copy()
            env.pop("EXECUTOR_OCI_ROOTFS_MANIFEST", None)
            env.update(
                {
                    "PRISM_SANDBOX_SYSTEMD_RUN": str(fake_runner),
                    "EXECUTOR_EGRESS_SOCKET": str(socket_path),
                    "EXECUTOR_EGRESS_TOKEN": token,
                    "EXECUTOR_EGRESS_EVENT_LOG": str(event_log),
                }
            )
            proc = await asyncio.to_thread(
                subprocess.run,
                [str(executor)],
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                env=env,
                timeout=60,
                check=False,
            )
            result = parse_result(proc.stdout)
            if proc.returncode != 0 or result.get("status") != "succeeded":
                print("executor failed", proc.returncode, proc.stdout, proc.stderr)
                return 1
            stdout = str(result.get("stdout", ""))
            if "input-ok" not in stdout or "upstream-ok" not in stdout:
                print("unexpected stdout", stdout)
                return 1
            if "unexpectedly-allowed" in stdout:
                print("non-allowlisted target unexpectedly allowed", stdout)
                return 1
            violations = result.get("violations")
            if not isinstance(violations, list) or not any(
                isinstance(item, dict) and item.get("host") == "192.0.2.1" and item.get("user") == job_id
                for item in violations
            ):
                print("missing violation in result", result)
                return 1
            events = [
                json.loads(line) for line in event_log.read_text(encoding="utf-8").splitlines() if line.strip()
            ]
            if not any(event.get("host") == "192.0.2.1" and event.get("user") == job_id for event in events):
                print("missing event log entry", events)
                return 1
            print("bwrap egress e2e passed")
            print(stdout.strip())
            return 0
        finally:
            await proxy.close(tcp_server)
            await proxy.close(unix_server)
            upstream.shutdown()
            upstream.server_close()


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
