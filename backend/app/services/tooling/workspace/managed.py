"""Server-owned workspaces. A tool caller cannot supply a tenant, root or team id."""

import asyncio
import hashlib
import re
from functools import lru_cache
from pathlib import PureWindowsPath

from sqlalchemy import Column, LargeBinary, MetaData, String, Table, create_engine, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import Conversation, Run, Team, ToolDefinition
from app.services.identity.teams import member_agent_ids
from app.services.storage.keys import normalize_key
from app.services.storage.registry import workspace_storage
from app.services.tooling.isolated_plugin import offline_executor_available

LIST, READ, WRITE, RUN = ("workspace.managed_" + op for op in ("list", "read", "write", "run"))
NAMES = frozenset({LIST, READ, WRITE, RUN})
LIMIT = 256 * 1024
_FILE = {"type": "string", "maxLength": 240, "minLength": 1}
_FILES = Table(
    "prism_workspace_files",
    MetaData(),
    Column("key", String(384), primary_key=True),
    Column("body", LargeBinary, nullable=False),
)


def ensure_managed_tools(db: Session) -> None:
    specs = {
        LIST: ("列出托管工作区的文件", {}),
        READ: ("读取托管工作区的 UTF-8 文件", {"path": _FILE}),
        WRITE: ("创建或覆盖托管工作区的文件", {"path": _FILE, "text": {"type": "string", "maxLength": LIMIT}}),
        RUN: (
            "在离线沙箱运行托管工作区脚本",
            {
                "files": {"type": "array", "items": _FILE, "minItems": 1, "maxItems": 64, "uniqueItems": True},
                "script": {"type": "string", "enum": ["build", "check", "test"]},
            },
        ),
    }
    for name, (label, fields) in specs.items():
        if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == name)):
            continue
        db.add(
            ToolDefinition(
                name=name,
                execution_type="builtin",
                enabled=True,
                read_only=name in {LIST, READ},
                timeout_seconds=90,
                description=label + "。团队会话中与协调者和成员共享；普通会话使用智能体私有空间。",
                input_schema={
                    "type": "object",
                    "properties": fields,
                    "required": list(fields),
                    "additionalProperties": False,
                },
            )
        )
    db.flush()


def managed_scope(db: Session, run_id: str, agent_id: str) -> str:
    run = db.get(Run, run_id) if run_id else None
    if not run or not agent_id or run.agent_id != agent_id:
        raise AppError(ErrorCode.POLICY_DENIED, "托管工作区需要有效的智能体运行", status_code=403)
    root = db.get(Run, run.parent_run_id) if run.parent_run_id else run
    conversation = db.get(Conversation, root.conversation_id) if root and root.conversation_id else None
    if not root or not conversation:
        raise AppError(ErrorCode.POLICY_DENIED, "运行未关联有效会话", status_code=403)
    scope = f"agent/{agent_id}"
    if conversation and conversation.team_id:
        team = db.get(Team, conversation.team_id)
        if (
            not team
            or team.supervisor_agent_id != root.agent_id
            or agent_id not in {team.supervisor_agent_id, *member_agent_ids(db, team.id)}
        ):
            raise AppError(ErrorCode.POLICY_DENIED, "当前智能体无权访问团队工作区", status_code=403)
        scope = f"team/{team.id}/{conversation.id}"
    return hashlib.sha256(f"{current_tenant()}\0{root.key_id}\0{scope}".encode()).hexdigest()


@lru_cache(maxsize=4)
def _database(url: str):
    engine = create_engine(url, pool_pre_ping=True)
    if engine.dialect.name not in {"postgresql", "sqlite"}:
        raise AppError(ErrorCode.VALIDATION_ERROR, "工作区数据库仅支持 PostgreSQL 或 SQLite", status_code=422)
    _FILES.create(engine, checkfirst=True)
    return engine


def _path(name: str) -> str:
    if (
        not name
        or len(name) > 240
        or normalize_key(name) != name
        or re.search(r'[:\\\x00-\x1f*?"<>|]', name)
        or any(p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved() for p in name.split("/"))
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "请使用工作区内的相对文件路径", status_code=422)
    return name


class ManagedWorkspace:
    def __init__(self, scope: str):
        self.prefix = f"workspaces/{scope}/"
        url = settings.workspace_database_url
        self.engine = _database(url) if url else None
        self.backend = (
            self.engine.dialect.name
            if self.engine
            else (settings.workspace_storage_backend.strip() or settings.storage_backend)
        )
        self.store = None if url else workspace_storage(self.backend)

    def paths(self) -> list[str]:
        if self.engine:
            with self.engine.connect() as conn:
                keys = conn.scalars(
                    select(_FILES.c.key)
                    .where(_FILES.c.key.startswith(self.prefix))
                    .order_by(_FILES.c.key)
                    .limit(501)
                ).all()
        else:
            keys = self.store.list_keys(self.prefix.rstrip("/"))
        return sorted(k[len(self.prefix) :] for k in keys if k.startswith(self.prefix))

    def read(self, path: str) -> bytes:
        key = self.prefix + _path(path)
        if self.engine:
            with self.engine.connect() as conn:
                body = conn.scalar(select(_FILES.c.body).where(_FILES.c.key == key))
        else:
            body = self.store.read_bytes(key) if self.store.exists(key) else None
        if body is None:
            raise AppError(ErrorCode.NOT_FOUND, "托管工作区文件不存在", status_code=404)
        if len(body) > LIMIT:
            raise AppError(ErrorCode.VALIDATION_ERROR, "文件超过 256 KiB", status_code=422)
        return body

    def write(self, path: str, text: str) -> int:
        key = self.prefix + _path(path)
        body = text.encode()
        if len(body) > LIMIT:
            raise AppError(ErrorCode.VALIDATION_ERROR, "文件超过 256 KiB", status_code=422)
        if self.engine:
            from sqlalchemy.dialects import postgresql, sqlite

            dialect = postgresql if self.backend == "postgresql" else sqlite
            stmt = dialect.insert(_FILES).values(key=key, body=body)
            with self.engine.begin() as conn:
                conn.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"body": body}))
        else:
            self.store.write_bytes(key, body)
        return len(body)


async def managed_action(scope: str, name: str, args: dict) -> dict:
    from app.services.tooling.workspace.actions import run_snapshot

    workspace = await asyncio.to_thread(ManagedWorkspace, scope)
    result = {"backend": workspace.backend}
    if name == LIST:
        paths = await asyncio.to_thread(workspace.paths)
        return {**result, "files": paths[:500], "truncated": len(paths) > 500}
    if name == READ:
        body = await asyncio.to_thread(workspace.read, args["path"])
        return {**result, "path": args["path"], "text": body.decode()}
    if name == WRITE:
        size = await asyncio.to_thread(workspace.write, args["path"], args["text"])
        return {**result, "path": args["path"], "bytes": size}
    if name != RUN or not offline_executor_available():
        raise AppError(ErrorCode.POLICY_DENIED, "请先启用离线 Docker 或 gVisor 执行器", status_code=403)
    files = {p: await asyncio.to_thread(workspace.read, p) for p in args["files"]}
    return {**result, **await run_snapshot(files, args["script"])}
