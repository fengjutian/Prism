from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

SDK_SRC = Path(__file__).resolve().parents[1] / "src"


def _write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return directory


def _plugin(root: Path) -> Path:
    manifest = {
        "apiVersion": "prism.plugin/v3",
        "id": "sdk_demo",
        "version": "0.1.0",
        "runtime": {"entrypoint": "main"},
        "components": {"tools": ["tools/echo.yaml"], "hooks": ["hooks/guard.yaml"]},
    }
    tool = {
        "id": "echo",
        "entry": "tools/echo.py",
        "class": "EchoTool",
        "input_schema": {"type": "object"},
    }
    hook = {
        "id": "guard",
        "entry": "hooks/guard.py",
        "class": "GuardHook",
        "events": ["before_tool"],
    }
    return _write(
        root,
        {
            "manifest.yaml": yaml.safe_dump(manifest, sort_keys=False),
            "main.py": "from prism_plugin import Plugin\n\nif __name__ == '__main__':\n    Plugin().run()\n",
            "tools/echo.yaml": yaml.safe_dump(tool, sort_keys=False),
            "tools/echo.py": (
                "from prism_plugin import Tool\n\n\n"
                "class EchoTool(Tool):\n"
                "    def invoke(self, arguments, config, context):\n"
                "        return {'echo': arguments, 'config': config}\n"
            ),
            "hooks/guard.yaml": yaml.safe_dump(hook, sort_keys=False),
            "hooks/guard.py": (
                "from prism_plugin import Hook\n\n\n"
                "class GuardHook(Hook):\n"
                "    def handle(self, event, payload, config, context):\n"
                "        return {'ok': True, 'deny': 'blocked'}\n"
            ),
        },
    )


class _Client:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process

    def request(self, request_id: int, method: str, params: dict | None = None) -> dict:
        assert self.process.stdin is not None
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        assert self.process.stdout is not None
        line = self.process.stdout.readline()
        return json.loads(line)


def test_sdk_process_round_trip(tmp_path):
    root = _plugin(tmp_path / "sdk_demo")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SDK_SRC)
    process = subprocess.Popen(
        [sys.executable, "main.py"],
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        client = _Client(process)
        init = client.request(1, "initialize")
        assert init["result"]["protocol"] == "prism.plugin/3"
        assert {item["type"] for item in init["result"]["components"]} == {"tool", "hook"}

        called = client.request(
            2,
            "invoke",
            {
                "component": "tool",
                "id": "echo",
                "arguments": {"text": "hi"},
                "config": {"prefix": "x"},
            },
        )
        assert called["result"] == {"ok": True, "result": {"echo": {"text": "hi"}, "config": {"prefix": "x"}}}

        hook = client.request(
            3,
            "invoke",
            {"component": "hook", "id": "guard", "event": "before_tool", "payload": {}},
        )
        assert hook["result"] == {"ok": True, "deny": "blocked"}

        missing = client.request(4, "invoke", {"component": "tool", "id": "nope", "arguments": {}})
        assert missing["result"]["ok"] is False
        assert "不存在" in missing["result"]["error"]
    finally:
        process.terminate()
        process.wait(timeout=10)
