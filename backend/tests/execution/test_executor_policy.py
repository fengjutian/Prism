"""执行器镜像策略：格式、摘要固定、白名单。"""

import pytest

from app.core.errors import AppError, ErrorCode
from app.services.execution.executor_policy import is_digest_pinned, validate_image

DIGEST = "sha256:" + "a" * 64
PINNED = f"python@3.12-slim@{DIGEST}".replace("@3.12-slim", ":3.12-slim")


# ---------------------------------------------------------------------------
# 格式
# ---------------------------------------------------------------------------


def test_accepts_plain_tag():
    assert validate_image("python:3.12-slim", require_digest=False, allowlist="") == "python:3.12-slim"


def test_accepts_registry_path():
    image = "ghcr.io/acme/runner:1.0"
    assert validate_image(image, require_digest=False, allowlist="") == image


def test_accepts_digest_pinned():
    assert validate_image(PINNED, require_digest=True, allowlist="") == PINNED


def test_strips_surrounding_whitespace():
    assert validate_image("  alpine:3.20  ", require_digest=False, allowlist="") == "alpine:3.20"


@pytest.mark.parametrize(
    "image",
    [
        "",
        "   ",
        "-it",  # 会被 docker 当成选项
        "--privileged",
        "python 3.12",  # 空格
        "python;rm -rf /",
        "python\n3.12",
        "a" * 201,
    ],
)
def test_rejects_invalid_images(image):
    with pytest.raises(AppError) as excinfo:
        validate_image(image, require_digest=False, allowlist="")
    assert excinfo.value.status_code == 422


@pytest.mark.parametrize(
    "digest",
    [
        "sha256:abc",  # 太短
        "sha256:" + "A" * 64,  # 大写
        "sha256:" + "z" * 64,  # 非十六进制
        "md5:" + "a" * 32,  # 算法不支持
        "",  # @ 后为空
    ],
)
def test_rejects_malformed_digest(digest):
    with pytest.raises(AppError) as excinfo:
        validate_image(f"python@{digest}", require_digest=False, allowlist="")
    assert excinfo.value.status_code == 422


# ---------------------------------------------------------------------------
# 摘要固定
# ---------------------------------------------------------------------------


def test_require_digest_rejects_tag_only():
    with pytest.raises(AppError) as excinfo:
        validate_image("python:3.12-slim", require_digest=True, allowlist="")
    assert excinfo.value.status_code == 422
    assert "摘要" in excinfo.value.message


def test_require_digest_accepts_pinned():
    assert validate_image(PINNED, require_digest=True, allowlist="") == PINNED


def test_is_digest_pinned():
    assert is_digest_pinned(PINNED) is True
    assert is_digest_pinned("python:3.12-slim") is False
    assert is_digest_pinned("python@sha256:abc") is False


# ---------------------------------------------------------------------------
# 白名单
# ---------------------------------------------------------------------------


def test_allowlist_permits_listed_image():
    assert (
        validate_image("python:3.12-slim", require_digest=False, allowlist="alpine:3.20, python:3.12-slim")
        == "python:3.12-slim"
    )


def test_allowlist_blocks_other_images():
    with pytest.raises(AppError) as excinfo:
        validate_image("ruby:3.3", require_digest=False, allowlist="python:3.12-slim")
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == ErrorCode.POLICY_DENIED


def test_empty_allowlist_means_no_restriction():
    assert validate_image("anything:1", require_digest=False, allowlist="") == "anything:1"
    assert validate_image("anything:1", require_digest=False, allowlist=" , ") == "anything:1"


# ---------------------------------------------------------------------------
# 接入：镜像不合法时不调用执行器
# ---------------------------------------------------------------------------


def test_executor_tool_rejects_bad_image_before_invoking(monkeypatch):
    """镜像校验必须发生在起容器之前，否则会白起一次进程。"""

    import asyncio

    from app.models.entities import ToolDefinition
    from app.services.tooling.core import executor as tool_executor

    called = {"count": 0}

    class Boom:
        async def run(self, **_kwargs):
            called["count"] += 1
            raise AssertionError("不该调用执行器")

    monkeypatch.setattr(tool_executor, "ExecutorClient", lambda: Boom())

    tool = ToolDefinition(
        name="runner",
        execution_type="executor",
        config={"runtime": "shell", "command_argument": "command", "image": "-it"},
        input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
        timeout_seconds=5,
    )

    with pytest.raises(AppError) as excinfo:
        asyncio.run(
            tool_executor._execute_executor(
                tool,
                {"command": "echo hi"},
                invocation_id=None,
                run_id=None,
                artifact_store=None,
            )
        )

    assert excinfo.value.status_code == 422
    assert called["count"] == 0
