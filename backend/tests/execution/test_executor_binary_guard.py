"""执行器输出的二进制守卫。

执行器侧用**严格 UTF-8 校验**代替有损解码（Rust 侧 `protocol::decode_output`），
并在结果里带上 `stdout_binary` / `stderr_binary` 标志位。这里验证 Python 侧
拿到这些标志位之后的行为：

- 二进制内容**绝不**外发（哪怕已经被旧执行器有损解码成 U+FFFD 乱码）；
- 干净的文本逐字节不变；
- 末尾被截断的半个多字节字符不算二进制。
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.core.config import settings
from app.services.execution.executor_client import BINARY_OUTPUT_NOTICE, ExecutorClient


def _body(**overrides: Any) -> dict[str, Any]:
    """造一条执行器结果。默认字段刻意**不含** `*_binary`——那是旧执行器的形状。"""
    body: dict[str, Any] = {
        "schema_version": "2",
        "status": "succeeded",
        "exit_code": 0,
        "stdout": "",
        "stderr": "",
        "stdout_truncated": False,
        "stderr_truncated": False,
        "duration_ms": 1,
        "artifacts": [],
    }
    body.update(overrides)
    return body


def _run(monkeypatch, body: dict[str, Any]):
    """用编排好的结果跑一次 `ExecutorClient.run`。"""
    seen: dict[str, Any] = {}

    async def fake_invoke(self, payload, timeout_seconds, *, on_log=None):
        seen.update(payload)
        return body

    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(ExecutorClient, "_invoke", fake_invoke)
    run = asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=5,
        )
    )
    return run, seen


def test_executor_violations_are_parsed(monkeypatch):
    run, _ = _run(
        monkeypatch,
        _body(
            violations=[
                {
                    "time": "2026-01-01T00:00:00Z",
                    "protocol": "http",
                    "method": "GET",
                    "user": "job-a",
                    "host": "denied.example",
                    "port": 443,
                    "reason": "not-allowlisted",
                }
            ]
        ),
    )
    assert len(run.violations) == 1
    assert run.violations[0].protocol == "http"
    assert run.violations[0].host == "denied.example"
    assert run.violations[0].port == 443
    assert run.violations[0].reason == "not-allowlisted"


def test_new_executor_binary_flag_discards_stdout(monkeypatch):
    """新执行器报了二进制：stdout 换成固定说明，原始内容不带走。"""
    run, _ = _run(monkeypatch, _body(stdout="", stdout_binary=True))

    assert run.stdout_binary is True
    assert run.stdout == BINARY_OUTPUT_NOTICE
    # 说明里不含任何原始字节
    assert "\x00" not in run.stdout


def test_binary_content_is_never_forwarded(monkeypatch):
    """哪怕执行器把二进制塞进 stdout，也不能原样进模型上下文。"""
    raw = "\x00\x01\x02\x7f"
    run, _ = _run(monkeypatch, _body(stdout=raw, stdout_binary=True))

    assert run.stdout_binary is True
    assert run.stdout == BINARY_OUTPUT_NOTICE
    for chunk in ("\x00", "\x01", "\x02", "\x7f"):
        assert chunk not in run.stdout


def test_legacy_executor_ufffd_is_treated_as_binary(monkeypatch):
    """旧执行器没有标志位：有损解码留下的 U+FFFD 就是二进制唯一的痕迹。"""
    run, _ = _run(monkeypatch, _body(stdout="PNG\ufffd\ufffd\ufffd"))

    assert run.stdout_binary is True
    assert run.stdout == BINARY_OUTPUT_NOTICE
    assert "\ufffd" not in run.stdout


def test_legacy_executor_clean_text_is_byte_identical(monkeypatch):
    """文本路径逐字节不变——守卫不能顺手改用户的输出。"""
    text = "hello 世界\nsecond line\n\ttabbed\n"
    run, _ = _run(monkeypatch, _body(stdout=text, stderr="警告：注意\n"))

    assert run.stdout_binary is False
    assert run.stderr_binary is False
    assert run.stdout == text
    assert run.stdout.encode("utf-8") == text.encode("utf-8")
    assert run.stderr == "警告：注意\n"


def test_truncated_tail_character_is_not_binary(monkeypatch):
    """末尾被截断的半个字符不是二进制。

    Rust 侧按 `valid_up_to()` 截断并报 `stdout_binary = false`，
    Python 侧不能把它误判成二进制。
    """
    # 执行器已经把末尾半个多字节字符切掉了
    truncated = "abc"
    run, _ = _run(monkeypatch, _body(stdout=truncated, stdout_binary=False))

    assert run.stdout_binary is False
    assert run.stdout == truncated


def test_explicit_flag_wins_over_ufffd_heuristic(monkeypatch):
    """新执行器说了「不是二进制」，就不许再用旧启发式猜。

    否则一个**合法**的 U+FFFD 字符会被旧启发式误判成二进制。
    """
    text = "replacement char:\n"
    run, _ = _run(monkeypatch, _body(stdout=text, stdout_binary=False))

    assert run.stdout_binary is False
    assert run.stdout == text


def test_binary_stderr_is_discarded_independently(monkeypatch):
    """stdout 与 stderr 各自判定，互不影响。"""
    run, _ = _run(
        monkeypatch,
        _body(stdout="ok\n", stderr="", stderr_binary=True),
    )

    assert run.stdout_binary is False
    assert run.stdout == "ok\n"
    assert run.stderr_binary is True
    assert run.stderr == BINARY_OUTPUT_NOTICE
