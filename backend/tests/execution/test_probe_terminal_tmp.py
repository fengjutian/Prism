"""在 pytest 环境下复现 terminal host 超时，并打印真实原因。

关键：pytest 的 tmp_path / monkeypatch / TestClient 与直接调用不同。
"""

from __future__ import annotations

import time

from app.core.config import settings
from app.services.execution import terminal, terminal_local


def test_probe_host_timeout(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "terminal_local_enabled", True)
    print("HAS_PWD 检测:", terminal_local.shutil.which("pwd", path=terminal_local.search_path()))
    print("search_path:", terminal_local.search_path()[:200])
    print("clamp_timeout(None):", terminal.clamp_timeout(None))
    print("executor_timeout_seconds:", settings.executor_timeout_seconds)
    print("executor_max_concurrency:", settings.executor_max_concurrency)
    print("executor_grace_seconds:", settings.executor_grace_seconds)

    start = time.perf_counter()
    response = client.post("/api/v1/terminal/exec", json={"command": "pwd"})
    print("HTTP 耗时: %.2fs" % (time.perf_counter() - start))
    print("status_code:", response.status_code)
    print("body:", response.json())

    # 直接跑一次，绕过 HTTP
    workspace = tmp_path / "ws"
    workspace.mkdir()
    start = time.perf_counter()
    run = __import__("asyncio").run(
        terminal_local.run(["pwd"], cwd=workspace, timeout_seconds=10)
    )
    print("直接调用 耗时: %.2fs" % (time.perf_counter() - start))
    print("直接调用 status:", run.status, "stdout:", repr(run.stdout[:120]))
    print("env PATH 前 200:", terminal_local.build_env(workspace)["PATH"][:200])
