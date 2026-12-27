"""Python 侧的隔离执行器客户端。

一次调用 = 启动一个 `agent-executor` 子进程，stdin 写 ExecutionRequest，
stdout 读结果。真正的隔离在 Rust 进程里由 Docker 提供，
这里只负责：

- 生成每次调用独立的工作目录（`workspace/output` 是产物目录）；
- 把工具参数翻译成容器内的 argv（shell / python 两种 runtime）；
- 在外层再加一道超时，防止执行器自身卡死；
- 把执行器故障映射成稳定的错误码，不把原始堆栈丢给调用方。

**输出是 NDJSON**（协议 v2）：执行期间先到若干条日志帧（每行一条），
最后一条才是结果。所以这里按行读，而不是一次性 `communicate()`——
这样容器输出能边跑边回调给上层，而不是等容器退出后才一次性拿到。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shlex
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2"
# 与 Rust 侧 MAX_REQUEST_BYTES 保持一致。
MAX_REQUEST_BYTES = 1024 * 1024
# asyncio 的 StreamReader 默认单行上限是 64 KiB；执行器的结果帧还要经过 JSON
# 转义（换行、引号等），实际行长度可能是输出上限的数倍。这里按输出上限给出
# 足够余量，避免合法的大输出被 readline() 当成超长行而直接失败。
_MIN_STREAM_LINE_LIMIT = 1024 * 1024
_VALID_STATUSES = {"succeeded", "failed", "timeout"}

# 二进制输出的固定说明。**不含任何字节内容**：二进制内容不会以任何形式
# （哪怕是被有损解码过的 U+FFFD 乱码）进入工具结果与模型上下文。
BINARY_OUTPUT_NOTICE = "输出包含二进制内容，已丢弃；如需查看请把输出重定向到文件"
# 流式日志超过输出上限后的固定说明，与 Rust 侧同义。
LOG_TRUNCATED_NOTICE = "[输出超过流式日志上限，已省略后续内容]"


@dataclass(frozen=True)
class ExecutorArtifact:
    """执行器报告的产物条目；大小由宿主机侧再次校验。"""

    path: str
    size: int


@dataclass(frozen=True)
class ExecutorLogLine:
    """执行期间流出的一行输出。"""

    stream: str
    text: str


@dataclass(frozen=True)
class ExecutorViolation:
    """被出口代理拒绝的一次目标访问，已按当前 job id 归属。"""

    time: str
    protocol: str
    method: str
    user: str
    host: str
    port: int
    reason: str


@dataclass(frozen=True)
class ExecutorRun:
    status: str
    exit_code: int | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    stdout_binary: bool
    stderr_binary: bool
    duration_ms: int
    artifacts: list[ExecutorArtifact]
    workspace_dir: Path
    job_id: str = ""
    violations: list[ExecutorViolation] = field(default_factory=list)


def _is_binary_flag(value: Any) -> bool | None:
    """读协议里的 `*_binary` 标志位。

    返回 None 表示「这个字段不存在」——旧执行器没有它，调用方要回退到旧判定。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    return None


def _resolve_output(body: dict[str, Any], stream: str, text: str) -> tuple[bool, str]:
    """判定一段输出是不是二进制，并给出可以安全外发的文本。

    - **新执行器**：直接读 `stdout_binary` / `stderr_binary` 标志位。
    - **旧执行器**（没有这个字段）：回退到「文本里含 U+FFFD 就当二进制」——
      旧执行器用 `from_utf8_lossy` 解码，二进制内容会变成 U+FFFD 乱码，
      这是当时唯一能看出来的痕迹。

    二进制时**绝不把原始内容带出去**：换成一句固定说明。
    """
    binary = _is_binary_flag(body.get(f"{stream}_binary"))
    if binary is None:
        binary = "\ufffd" in text
    if not binary:
        return False, text
    return True, BINARY_OUTPUT_NOTICE


# 每个事件循环一个信号量。测试里每个用例用 asyncio.run 新建循环，
# 复用同一个 Semaphore 会在跨循环时出问题，所以按 loop id 分开存。
_semaphores: dict[int, asyncio.Semaphore] = {}


def parse_log_line(line: str) -> tuple[str, str] | None:
    """把一行 NDJSON 解析成 `(stream, text)`。

    协议 v2 的日志帧是 `{"kind":"log","stream":...,"text":...}`。
    不是日志帧时返回 None——调用方要能区分「这不是日志」和「这是一条空日志」。

    字段类型不对也不算日志帧：把 `{"kind":"log","stream":1}` 当成日志，
    就会把一个坏帧当成真日志显示出去。
    """
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("kind") != "log":
        return None
    stream = payload.get("stream")
    text = payload.get("text")
    if stream is None:
        stream = "stdout"
    if not isinstance(stream, str) or not isinstance(text, str):
        return None
    return stream, text


def _semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    semaphore = _semaphores.get(id(loop))
    if semaphore is None:
        semaphore = asyncio.Semaphore(max(1, settings.executor_max_concurrency))
        _semaphores[id(loop)] = semaphore
    return semaphore


def _stream_line_limit() -> int:
    """单行 NDJSON 的读取上限：输出上限的 8 倍，保证 JSON 转义后仍留有余量。"""
    return max(_MIN_STREAM_LINE_LIMIT, int(settings.executor_max_output_bytes) * 8 + 65536)


def _executor_command() -> list[str]:
    raw = settings.executor_command.strip()
    if not raw:
        raise AppError(
            ErrorCode.EXECUTOR_NOT_AVAILABLE,
            "EXECUTOR_COMMAND 为空，无法启动隔离执行器",
            status_code=501,
        )
    # Windows 路径里的反斜杠会被 shlex 当转义符；如果整串就是一个存在的文件，
    # 直接当成单一路径，避免用户被迫写正斜杠。
    if Path(raw).is_file():
        return [raw]
    parts = shlex.split(raw, posix=True)
    if not parts:
        raise AppError(
            ErrorCode.EXECUTOR_NOT_AVAILABLE,
            "EXECUTOR_COMMAND 解析后为空，无法启动隔离执行器",
            status_code=501,
        )
    return parts


def _executor_environment() -> dict[str, str]:
    """把构造沙箱所需的设置显式传给执行器子进程。

    这些值可能只出现在 backend/.env 里；Pydantic 读取 .env 不会自动写入
    当前进程的环境，因此只靠继承会让 Rust executor 看不到它们。
    """
    env = os.environ.copy()
    overrides = {
        "EXECUTOR_EGRESS_SOCKET": settings.executor_egress_socket,
        "EXECUTOR_EGRESS_TOKEN": settings.executor_egress_token,
        "EXECUTOR_EGRESS_EVENT_LOG": settings.executor_egress_event_log,
        "EXECUTOR_OCI_RUNTIME": settings.executor_oci_runtime,
        "EXECUTOR_OCI_ROOTFS_MANIFEST": settings.executor_oci_rootfs_manifest,
        "EXECUTOR_OCI_SECCOMP": settings.executor_oci_seccomp,
    }
    for key, value in overrides.items():
        if value:
            env[key] = value
    return env


def _default_user() -> str:
    """容器内默认用户。

    POSIX 上用后端进程自己的 uid:gid：这样 workspace（mkdtemp 的 0700）不需要放开权限，
    产物也归后端用户所有。Windows 的 Docker Desktop 绑定挂载不按 uid 鉴权，用 0:0。
    """
    if os.name == "posix":
        return f"{os.getuid()}:{os.getgid()}"
    return "0:0"


def command_argv(runtime: str, command: str) -> list[str]:
    """把 runtime + 命令翻译成容器内 argv。

    注意这里不做任何字符串拼接式的 shell 包装：`sh -lc` 是容器内解释执行，
    宿主机只负责把参数原样传给 docker，因此不存在宿主机命令注入。
    """
    if runtime == "shell":
        return ["sh", "-lc", command]
    if runtime == "python":
        return ["python", "-I", "-B", "-c", command]
    raise AppError(
        ErrorCode.TOOL_EXECUTION_FAILED,
        f"不支持的 executor runtime: {runtime}",
        status_code=500,
    )


def _apply_tool_allowlist(tool_name: str, global_allowlist: list[str]) -> list[str]:
    """按服务端工具映射收窄白名单；只允许全局列表的子集。"""
    raw = (settings.executor_egress_tool_allowlists or "").strip()
    if not raw:
        return global_allowlist
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_TOOL_ALLOWLISTS 不是合法 JSON",
            status_code=500,
        ) from exc
    if not isinstance(parsed, dict):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_TOOL_ALLOWLISTS 必须是 JSON 对象且值为字符串",
            status_code=500,
        )
    mapping: dict[str, list[str]] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                "EXECUTOR_EGRESS_TOOL_ALLOWLISTS 必须是 JSON 对象且值为字符串",
                status_code=500,
            )
        mapping[key] = [item.strip().lower() for item in value.split(",") if item.strip()]
    if tool_name not in mapping:
        return global_allowlist
    selected = mapping[tool_name]
    if not selected:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            f"工具 {tool_name} 的 EXECUTOR_EGRESS_TOOL_ALLOWLISTS 不能为空",
            status_code=500,
        )
    global_set = set(global_allowlist)
    if any(rule not in global_set for rule in selected):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            f"工具 {tool_name} 的 EXECUTOR_EGRESS_TOOL_ALLOWLISTS 必须是 EXECUTOR_EGRESS_ALLOWLIST 的子集",
            status_code=500,
        )
    return selected


def _apply_command_allowlist(tool_name: str, command: str, tool_allowlist: list[str]) -> list[str]:
    """按服务端命令前缀映射再收窄；最长匹配前缀生效。"""
    raw = (settings.executor_egress_command_allowlists or "").strip()
    if not raw:
        return tool_allowlist
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 不是合法 JSON",
            status_code=500,
        ) from exc
    if not isinstance(parsed, dict):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 的格式必须是 {工具名: [{prefix, allowlist}]}",
            status_code=500,
        )
    entries = parsed.get(tool_name)
    if entries is None:
        return tool_allowlist
    if not isinstance(entries, list):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 的格式必须是 {工具名: [{prefix, allowlist}]}",
            status_code=500,
        )
    normalized = command.lstrip()
    tool_rules = set(tool_allowlist)
    matched_prefix = ""
    matched: list[str] | None = None
    for item in entries:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("prefix"), str)
            or not isinstance(item.get("allowlist"), str)
            or not item["prefix"]
        ):
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 的格式必须是 {工具名: [{prefix, allowlist}]}",
                status_code=500,
            )
        command_rules = [part.strip().lower() for part in item["allowlist"].split(",") if part.strip()]
        if not command_rules:
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                f"工具 {tool_name} 的 EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 条目不能为空",
                status_code=500,
            )
        if any(rule not in tool_rules for rule in command_rules):
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                f"工具 {tool_name} 的 EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 必须是当前工具白名单的子集",
                status_code=500,
            )
        if normalized.startswith(item["prefix"]) and len(item["prefix"]) > len(matched_prefix):
            matched_prefix = item["prefix"]
            matched = command_rules
    return matched if matched is not None else tool_allowlist


def network_policy(tool_name: str = "", command: str = "") -> dict[str, Any]:
    """按服务端配置生成网络策略。

    **调用方（模型、工具定义）不能自带网络策略**——能出网就是一项
    宿主级权限，只能由运维在服务端配置决定。

    全局 ``EXECUTOR_EGRESS_ALLOWLIST`` 是上限；可选的
    ``EXECUTOR_EGRESS_TOOL_ALLOWLISTS`` 可按服务端工具名收窄为它的子集，
    ``EXECUTOR_EGRESS_COMMAND_ALLOWLISTS`` 再按命令前缀收窄（最长前缀生效）。
    这里把生效的白名单带进请求，让执行器确认「确实声明了白名单」；真正执行
    放行的是出口代理，按任务规则目录中的 job 文件读取同样的列表。
    """
    mode = (settings.executor_network_mode or "none").strip().lower()
    if mode == "none":
        return {"mode": "none", "allowlist": [], "proxy": None}
    if mode != "allowlist":
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            f"未知的 EXECUTOR_NETWORK_MODE：{mode}（只支持 none / allowlist）",
            status_code=500,
        )

    allowlist = [
        item.strip().lower() for item in (settings.executor_egress_allowlist or "").split(",") if item.strip()
    ]
    if not allowlist:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_NETWORK_MODE=allowlist 时必须配置 EXECUTOR_EGRESS_ALLOWLIST",
            status_code=500,
        )
    proxy = (settings.executor_network_proxy or "").strip()
    if not proxy:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_NETWORK_MODE=allowlist 时必须配置 EXECUTOR_NETWORK_PROXY（出口代理地址）",
            status_code=500,
        )
    egress_network = (settings.executor_egress_network or "").strip()
    if not egress_network:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_NETWORK_MODE=allowlist 时必须配置隔离的 EXECUTOR_EGRESS_NETWORK",
            status_code=500,
        )
    rules_dir = (settings.executor_egress_rules_dir or "").strip()
    tool_allowlists = (settings.executor_egress_tool_allowlists or "").strip()
    command_allowlists = (settings.executor_egress_command_allowlists or "").strip()
    token = (settings.executor_egress_token or "").strip()
    if tool_allowlists and (not rules_dir or not token):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "配置 EXECUTOR_EGRESS_TOOL_ALLOWLISTS 时必须同时配置 "
            "EXECUTOR_EGRESS_RULES_DIR 和 EXECUTOR_EGRESS_TOKEN",
            status_code=500,
        )
    if command_allowlists and (not rules_dir or not token):
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "配置 EXECUTOR_EGRESS_COMMAND_ALLOWLISTS 时必须同时配置 "
            "EXECUTOR_EGRESS_RULES_DIR 和 EXECUTOR_EGRESS_TOKEN",
            status_code=500,
        )
    if rules_dir and not Path(rules_dir).is_absolute():
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "EXECUTOR_EGRESS_RULES_DIR 必须是绝对路径",
            status_code=500,
        )
    if rules_dir and not token:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "配置 EXECUTOR_EGRESS_RULES_DIR 时必须配置 EXECUTOR_EGRESS_TOKEN",
            status_code=500,
        )
    allowlist = _apply_tool_allowlist(tool_name, allowlist)
    allowlist = _apply_command_allowlist(tool_name, command, allowlist)
    return {"mode": "allowlist", "allowlist": allowlist, "proxy": proxy}


async def _drain(stream: asyncio.StreamReader | None) -> None:
    """把子进程的 stderr 读掉。

    不读会导致管道写满而卡住子进程。内容只用于诊断，不参与协议解析。
    """
    if stream is None:
        return
    with contextlib.suppress(Exception):
        while await stream.read(4096):
            pass


def _write_job_rules(directory: Path, job_id: str, allowlist: list[str]) -> Path:
    """原子写入本任务的规则文件；代理按 job id 读取。"""
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / f"{job_id}.rules"
        temporary = directory / f".{job_id}.tmp"
        temporary.write_text(",".join(allowlist), encoding="utf-8")
        with contextlib.suppress(OSError):
            temporary.chmod(0o600)
        temporary.replace(path)
        return path
    except OSError as exc:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            f"无法写入每任务网络规则：{exc}",
            status_code=500,
        ) from exc


class ExecutorClient:
    async def run(
        self,
        *,
        tool_name: str,
        runtime: str,
        command: str,
        image: str,
        timeout_seconds: float,
        inputs: list[dict[str, str]] | None = None,
        on_log: Callable[[ExecutorLogLine], None] | None = None,
        workspace_dir: Path | None = None,
        require_offline: bool = False,
    ) -> ExecutorRun:
        """执行一次调用。

        `on_log` 会在容器运行期间被逐行调用（同步回调），
        用于把执行日志实时送到前端。

        `workspace_dir` 传入时**复用调用方已有的工作区**（终端会话模式用），
        此时本方法既不创建也不删除目录——目录的生命周期归调用方管。
        不传时行为与以前逐字节一致：每次调用建一个临时工作区，失败即删。
        """
        if not settings.executor_enabled:
            raise AppError(
                ErrorCode.EXECUTOR_NOT_AVAILABLE,
                "隔离执行器未启用（需要 EXECUTOR_ENABLED=true、Docker 与 agent-executor）",
                status_code=501,
            )

        network = network_policy(tool_name, command)
        backend = settings.executor_sandbox_backend
        if require_offline and (
            network["mode"] != "none" or backend not in {"docker", "gvisor", "bwrap", "oci", "auto"} or inputs
        ):
            raise AppError(ErrorCode.POLICY_DENIED, "目录隔离要求禁网且无额外宿主机挂载", status_code=403)
        owns_workspace = workspace_dir is None
        if owns_workspace:
            workspace = Path(tempfile.mkdtemp(prefix="agent-exec-", dir=settings.executor_workdir or None))
        else:
            workspace = Path(workspace_dir)  # type: ignore[arg-type]
        rules_path: Path | None = None
        try:
            try:
                (workspace / "output").mkdir(parents=True, exist_ok=True)
                job_id = uuid4().hex
                payload = {
                    "schema_version": PROTOCOL_VERSION,
                    "job_id": job_id,
                    "tool": tool_name,
                    "image": image,
                    "argv": command_argv(runtime, command),
                    "workspace_dir": str(workspace),
                    "timeout_seconds": timeout_seconds,
                    "memory_mb": settings.executor_memory_mb,
                    "cpus": settings.executor_cpus,
                    "pids_limit": settings.executor_pids_limit,
                    "max_output_bytes": settings.executor_max_output_bytes,
                    "max_artifact_bytes": settings.executor_max_artifact_bytes,
                    "max_total_artifact_bytes": settings.executor_max_total_artifact_bytes,
                    "max_artifacts": settings.executor_max_artifacts,
                    # 只读输入挂载：来源与目标都已由 Python 侧校验过
                    "inputs": inputs or [],
                    # 网络策略与沙箱后端：都由服务端配置决定，调用方不能自带
                    "network": network,
                    "egress_network": (
                        settings.executor_egress_network.strip() if network["mode"] == "allowlist" else None
                    ),
                    "sandbox": {"backend": backend},
                }
                # 显式指定容器用户：与 workspace 的属主保持一致，避免放宽目录权限。
                payload["user"] = settings.executor_user or _default_user()
                rules_dir = (settings.executor_egress_rules_dir or "").strip()
                if network["mode"] == "allowlist" and rules_dir:
                    rules_path = _write_job_rules(Path(rules_dir), job_id, network["allowlist"])

                body = await self._invoke(payload, timeout_seconds, on_log=on_log)
                return self._to_run(body, workspace)
            except BaseException:
                # 只有自己建的工作区才删；调用方传进来的目录不能碰。
                if owns_workspace:
                    shutil.rmtree(workspace, ignore_errors=True)
                raise
        finally:
            if rules_path is not None:
                with contextlib.suppress(OSError):
                    rules_path.unlink()

    async def _invoke(
        self,
        payload: dict[str, Any],
        timeout_seconds: float,
        *,
        on_log: Callable[[ExecutorLogLine], None] | None = None,
    ) -> dict[str, Any]:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(raw) > MAX_REQUEST_BYTES:
            raise AppError(
                ErrorCode.TOOL_ARGUMENTS_INVALID,
                f"执行请求超过 {MAX_REQUEST_BYTES} 字节上限",
                status_code=422,
            )

        outer_timeout = max(0.5, timeout_seconds + settings.executor_grace_seconds)
        command = _executor_command()
        async with _semaphore():
            try:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=_stream_line_limit(),
                    env=_executor_environment(),
                )
            except FileNotFoundError as exc:
                raise AppError(
                    ErrorCode.EXECUTOR_NOT_AVAILABLE,
                    f"找不到执行器可执行文件：{command[0]}（请构建 rust-executor 或配置 EXECUTOR_COMMAND）",
                    status_code=501,
                ) from exc
            except OSError as exc:
                logger.warning(
                    "failed to spawn executor",
                    extra={"fields": {"command": command[0], "error": str(exc)}},
                )
                raise AppError(ErrorCode.EXECUTOR_ERROR, "无法启动隔离执行器", status_code=502) from exc

            try:
                body = await asyncio.wait_for(
                    self._read_stream(process, raw, on_log=on_log),
                    timeout=outer_timeout,
                )
            except TimeoutError as exc:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(process.wait(), timeout=5)
                raise AppError(
                    ErrorCode.TOOL_TIMEOUT,
                    f"执行器在 {outer_timeout:.0f}s 内没有返回结果",
                    status_code=504,
                ) from exc
            except BaseException:
                # 取消（例如服务关闭）时也要收掉子进程，避免留下孤儿执行器。
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(process.wait(), timeout=5)
                raise

        if process.returncode not in (0, 1):
            logger.warning(
                "executor exited unexpectedly",
                extra={
                    "fields": {
                        "returncode": process.returncode,
                    }
                },
            )

        return body

    async def _read_stream(
        self,
        process: asyncio.subprocess.Process,
        raw: bytes,
        *,
        on_log: Callable[[ExecutorLogLine], None] | None,
    ) -> dict[str, Any]:
        """读执行器的 NDJSON 输出：日志帧先到，结果帧最后到。

        stderr 单独读掉但不作为协议解析——它是给运维看的诊断信息。
        """
        assert process.stdin is not None
        assert process.stdout is not None
        process.stdin.write(raw)
        await process.stdin.drain()
        process.stdin.close()

        stderr_task = asyncio.create_task(_drain(process.stderr))
        result: dict[str, Any] | None = None
        try:
            while True:
                line = await process.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if not text:
                    continue
                log_line = parse_log_line(text)
                if log_line is not None:
                    if on_log is not None:
                        on_log(ExecutorLogLine(stream=log_line[0], text=log_line[1]))
                    continue
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning(
                        "executor emitted non-JSON line",
                        extra={"fields": {"line": text[:200]}},
                    )
                    continue
                if not isinstance(payload, dict):
                    continue
                # 最后一条是结果
                result = payload
        finally:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(process.wait(), timeout=5)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(stderr_task, timeout=5)

        if result is None:
            raise AppError(ErrorCode.EXECUTOR_ERROR, "隔离执行器返回了无法解析的结果", status_code=502)
        if result.get("schema_version") != PROTOCOL_VERSION:
            raise AppError(ErrorCode.EXECUTOR_ERROR, "隔离执行器返回了不兼容的协议版本", status_code=502)
        return result

    def _to_run(self, body: dict[str, Any], workspace: Path) -> ExecutorRun:
        status = str(body.get("status") or "")
        if status == "rejected":
            raw_error = body.get("error")
            error = raw_error if isinstance(raw_error, dict) else {}
            code = str(error.get("code") or "")
            message = str(error.get("message") or "").strip()[:300]
            if code == "executor_unavailable":
                raise AppError(
                    ErrorCode.EXECUTOR_NOT_AVAILABLE,
                    message or "隔离执行器不可用（Docker 未就绪）",
                    status_code=501,
                )
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                message or "隔离执行器拒绝了执行请求",
                status_code=502,
            )

        if status not in _VALID_STATUSES:
            raise AppError(
                ErrorCode.EXECUTOR_ERROR,
                f"隔离执行器返回了未知状态：{status or '<empty>'}",
                status_code=502,
            )

        artifacts: list[ExecutorArtifact] = []
        for item in body.get("artifacts") or []:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            size = item.get("size")
            if isinstance(path, str) and isinstance(size, int) and size >= 0:
                artifacts.append(ExecutorArtifact(path=path, size=size))

        stdout_binary, stdout_text = _resolve_output(body, "stdout", str(body.get("stdout") or ""))
        stderr_binary, stderr_text = _resolve_output(body, "stderr", str(body.get("stderr") or ""))
        violations: list[ExecutorViolation] = []
        for item in body.get("violations") or []:
            if not isinstance(item, dict):
                continue
            port = item.get("port")
            violations.append(
                ExecutorViolation(
                    time=str(item.get("time") or ""),
                    protocol=str(item.get("protocol") or ""),
                    method=str(item.get("method") or ""),
                    user=str(item.get("user") or ""),
                    host=str(item.get("host") or ""),
                    port=port if isinstance(port, int) else 0,
                    reason=str(item.get("reason") or ""),
                )
            )

        return ExecutorRun(
            status=status,
            exit_code=body.get("exit_code") if isinstance(body.get("exit_code"), int) else None,
            stdout=stdout_text,
            stderr=stderr_text,
            stdout_truncated=bool(body.get("stdout_truncated")),
            stderr_truncated=bool(body.get("stderr_truncated")),
            stdout_binary=stdout_binary,
            stderr_binary=stderr_binary,
            duration_ms=int(body["duration_ms"]) if isinstance(body.get("duration_ms"), int) else 0,
            artifacts=artifacts,
            workspace_dir=workspace,
            job_id=str(body.get("job_id") or ""),
            violations=violations,
        )
