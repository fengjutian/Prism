"""受控命令控制台（含会话模式）的请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class TerminalCommandRead(BaseModel):
    name: str
    description: str


class TerminalCatalog(BaseModel):
    commands: list[TerminalCommandRead]
    allowed_commands: list[str]
    max_timeout_seconds: float
    max_command_chars: int
    # 会话功能是否开启（部署属性）。前端据此决定要不要显示会话入口。
    sessions_enabled: bool = False
    # 实际执行后端：executor（容器隔离）或 host（宿主直跑，**非隔离**）。
    backend: str = "executor"


class TerminalExecRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=500)
    timeout_seconds: float | None = Field(default=None, ge=0.5, le=10)


class TerminalExecResult(BaseModel):
    command: str
    status: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    duration_ms: int = 0
    image: str
    # executor（容器）或 host（宿主直跑，非隔离）。
    backend: str = "executor"


class TerminalSessionRead(BaseModel):
    id: str
    created_at: float
    last_active_at: float
    # 硬 TTL 到期时间与空闲到期时间（epoch 秒）。
    expires_at: float
    idle_expires_at: float
    # 会话当前目录（相对工作区根；"" 表示根）。
    cwd: str
    commands: int
    workspace_bytes: int
    status: str = "active"


class TerminalSessionList(BaseModel):
    sessions: list[TerminalSessionRead]


class TerminalSessionCommand(BaseModel):
    command: str
    cwd: str = ""
    status: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    at: float


class TerminalSessionDetail(TerminalSessionRead):
    history: list[TerminalSessionCommand] = []


class TerminalSessionExecRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=500)
    timeout_seconds: float | None = Field(default=None, ge=0.5, le=10)


class TerminalSessionExecResult(BaseModel):
    session_id: str
    command: str
    cwd: str
    status: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    duration_ms: int = 0
    image: str
    # executor（容器）或 host（宿主直跑，非隔离）。
    backend: str = "executor"


class TerminalSessionFile(BaseModel):
    path: str
    size: int
    is_dir: bool


class TerminalSessionFiles(BaseModel):
    session_id: str
    files: list[TerminalSessionFile]
