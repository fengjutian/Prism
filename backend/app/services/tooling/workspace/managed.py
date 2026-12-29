"""Server-owned workspaces. A tool caller cannot supply a tenant, root or team id."""

import asyncio
import base64
import fnmatch
import hashlib
import os
import re
import stat
import tempfile
import threading
from contextlib import contextmanager
from functools import lru_cache, partial
from importlib import import_module
from itertools import islice
from pathlib import Path, PureWindowsPath
from typing import Any

from sqlalchemy import Column, LargeBinary, MetaData, String, Table, create_engine, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.core.tool_scope import permits
from app.models.entities import Agent, Conversation, Run, Team, TeamProject, ToolDefinition, ToolInvocation
from app.services.agents.collaboration.team_runtime import restore_project, team_profile
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.governance.policy import PolicyEngine
from app.services.identity.teams import member_agent_ids
from app.services.storage.base import StorageBackend
from app.services.storage.keys import normalize_key
from app.services.storage.registry import workspace_storage
from app.services.tooling.builtin import scoped
from app.services.tooling.builtin.delivery import run_deliver_tool
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.isolated_plugin import offline_executor_available
from app.services.tooling.office.local import local_catalog
from app.services.tooling.workspace.actions import run_snapshot
from app.services.tooling.workspace.directory_tree import _root, _walk_files
from app.services.tooling.workspace.local_directory import (
    MAX_BYTES,
    _directory_snapshot,
    _file_parts,
    _open_file,
    make_local_directory,
    read_local_bytes,
)

_load_msvcrt = partial(import_module, "msvcrt")
_load_fcntl = partial(import_module, "fcntl")

LIST, READ, WRITE, RUN = ("workspace.managed_" + op for op in ("list", "read", "write", "run"))
SEARCH, EDIT, DELIVER = ("workspace.managed_" + op for op in ("search", "edit", "deliver"))
NAMES = frozenset({LIST, READ, WRITE, RUN, SEARCH, EDIT, DELIVER})
DISPATCH = {"spawn_subagent", "spawn_subagents"}
_locks = [threading.Lock() for _ in range(64)]
LIMIT = 256 * 1024
_FILE = {"type": "string", "maxLength": 240, "minLength": 1}
_FILES = Table(
    "prism_workspace_files",
    MetaData(),
    Column("key", String(384), primary_key=True),
    Column("body", LargeBinary, nullable=False),
)


def ensure_managed_tools(db: Session) -> None:
    specs: dict[str, tuple[str, dict[str, Any]]] = {
        LIST: ("列出当前工作区文件", {}),
        READ: ("读取工作区文件，二进制可选 base64", {"path": _FILE}),
        WRITE: (
            "创建或覆盖工作区文件，二进制可选 base64",
            {"path": _FILE, "text": {"type": "string", "maxLength": 4 * ((LIMIT + 2) // 3)}},
        ),
        SEARCH: (
            "按文件名通配符和可选正文片段搜索工作区",
            {"pattern": {"type": "string", "minLength": 1, "maxLength": 240}},
        ),
        EDIT: (
            "将文件中唯一匹配的 old 替换为 new",
            {
                "path": _FILE,
                "old": {"type": "string", "minLength": 1, "maxLength": LIMIT},
                "new": {"type": "string", "maxLength": LIMIT},
            },
        ),
        DELIVER: ("把当前工作区文件登记为产物，返回下载链接", {"path": _FILE}),
        RUN: (
            "在离线沙箱运行工作区脚本。可选 output 将 /workspace/output 下的指定文件写回工作区同名路径",
            {
                "files": {"type": "array", "items": _FILE, "minItems": 1, "maxItems": 64, "uniqueItems": True},
                "script": {"type": "string", "enum": ["build", "check", "test"]},
            },
        ),
    }
    for name, (label, fields) in specs.items():
        existing = db.scalar(select(ToolDefinition).where(ToolDefinition.name == name))
        required = list(fields)
        if name in {READ, WRITE}:
            fields["encoding"] = {"type": "string", "enum": ["utf-8", "base64"]}
        if name in {WRITE, EDIT}:
            fields["expected_sha256"] = {
                "type": "string",
                "pattern": "^(missing|[a-f0-9]{64})$",
                "description": "填写最近读取的 sha256，或用 missing 只创建新文件。版本冲突时重新读取并合并。",
            }
        if name == SEARCH:
            fields["query"] = {"type": "string", "minLength": 1, "maxLength": 512}
        if name == RUN:
            fields["output"] = _FILE
        schema = {"type": "object", "properties": fields, "required": required, "additionalProperties": False}
        description = label + "。团队会话统一使用同一个授权工作区，路径必须相对。"
        if existing:
            if existing.execution_type == "builtin":
                existing.input_schema = schema
                existing.description = description
            continue
        db.add(
            ToolDefinition(
                name=name,
                execution_type="builtin",
                enabled=True,
                read_only=name in {LIST, READ, SEARCH},
                timeout_seconds=90,
                description=description,
                input_schema=schema,
            )
        )
    db.flush()


def workspace_context(db: Session, run: Run | None):
    root: Run | None = run
    chain = set()
    while root and root.parent_run_id:
        if root.id in chain:
            raise AppError(ErrorCode.POLICY_DENIED, "运行链无效", status_code=403)
        chain.add(root.id)
        root = db.get(Run, root.parent_run_id)
    conversation = db.get(Conversation, root.conversation_id) if root and root.conversation_id else None
    if not root or not conversation:
        raise AppError(ErrorCode.POLICY_DENIED, "运行未关联有效会话", status_code=403)
    if conversation.workspace_grants is not None and not conversation.team_id:
        raise AppError(ErrorCode.POLICY_DENIED, "团队工作区已解除绑定", status_code=403)
    return root, conversation


def managed_scope(db: Session, run_id: str, agent_id: str | None) -> str:
    run = db.get(Run, run_id) if run_id else None
    if not run or not agent_id or run.agent_id != agent_id:
        raise AppError(ErrorCode.POLICY_DENIED, "工作区需要有效的智能体运行", status_code=403)
    root, conversation = workspace_context(db, run)
    scope = f"agent/{agent_id}"
    if conversation and conversation.team_id:
        team = db.get(Team, conversation.team_id)
        if (
            not team
            or team.supervisor_agent_id != root.agent_id
            or conversation.agent_id != root.agent_id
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

    def _storage(self) -> StorageBackend:
        # 没有 engine 时 store 一定存在（见 __init__）；这里只把 Optional 收窄。
        assert self.store is not None
        return self.store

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
            keys = self._storage().list_keys(self.prefix.rstrip("/"))
        return sorted(k[len(self.prefix) :] for k in keys if k.startswith(self.prefix))

    def read(self, path: str) -> bytes:
        key = self.prefix + _path(path)
        if self.engine:
            with self.engine.connect() as conn:
                body = conn.scalar(select(_FILES.c.body).where(_FILES.c.key == key))
        else:
            store = self._storage()
            body = store.read_bytes(key) if store.exists(key) else None
        if body is None:
            raise AppError(ErrorCode.NOT_FOUND, "托管工作区文件不存在", status_code=404)
        if len(body) > LIMIT:
            raise AppError(ErrorCode.VALIDATION_ERROR, "文件超过 256 KiB", status_code=422)
        return body

    def write(self, path: str, text: str | bytes) -> int:
        key = self.prefix + _path(path)
        body = text.encode() if isinstance(text, str) else text
        if len(body) > LIMIT:
            raise AppError(ErrorCode.VALIDATION_ERROR, "文件超过 256 KiB", status_code=422)
        if self.engine:
            dialect = postgresql if self.backend == "postgresql" else sqlite
            stmt = dialect.insert(_FILES).values(key=key, body=body)
            with self.engine.begin() as conn:
                conn.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"body": body}))
        else:
            self._storage().write_bytes(key, body)
        return len(body)


def desktop_binding(db: Session, team: Team) -> dict[str, str]:
    grants = {}
    roots = set()
    try:
        if current_tenant() != DEFAULT_TENANT:
            raise ValueError
        for key in {team.supervisor_agent_id, *member_agent_ids(db, team.id)}:
            agent = db.get(Agent, key)
            root, grant = _directory_snapshot(agent_id=key)
            if (
                not agent
                or agent.local_directory_access not in {"read", "edit"}
                or agent.local_directory_grant_key != grant
            ):
                raise ValueError
            grants[key] = grant
            roots.add(root.resolve(strict=True))
        if len(roots) != 1:
            raise ValueError
    except (ValueError, OSError) as exc:
        raise AppError(
            ErrorCode.POLICY_DENIED, "请先为协调者和所有成员授权同一个桌面目录。", status_code=403
        ) from exc
    return grants


class DesktopWorkspace:
    backend = "desktop"

    def __init__(self, grant: str, writable: bool):
        self.grant = grant
        self.writable = writable

    def paths(self):
        return sorted(islice(_walk_files(_root(self.grant), [], None), 501))

    def read(self, path):
        return read_local_bytes(_path(path), grant_key=self.grant)

    def write(self, path, text):
        if not self.writable:
            raise AppError(ErrorCode.POLICY_DENIED, "该成员的工作目录为只读", status_code=403)
        data = text.encode() if isinstance(text, str) else text
        if len(data) > MAX_BYTES:
            raise AppError(ErrorCode.VALIDATION_ERROR, "文件超过桌面写入限制", status_code=422)
        try:
            root, _ = _directory_snapshot(grant_key=self.grant)
            parts = _file_parts(_path(path))
            for n in range(1, len(parts)):
                if not root.joinpath(*parts[:n]).exists():
                    make_local_directory({"path": "/".join(parts[:n])}, grant_key=self.grant)
            create = not root.joinpath(*parts).exists()
            fd = _open_file(root, parts, write=True, create=create)
            with os.fdopen(fd, "wb" if create else "r+b") as stream:
                # The Windows exclusive-create handle is write-only. Existing
                # files require the same handle checks as local_directory.modify.
                if not create:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
                        raise ValueError
                stream.write(data)
                if not create:
                    stream.truncate()
            return len(data)
        except (OSError, ValueError) as exc:
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "无法安全写入授权工作目录", status_code=422) from exc


def workspace_access(db: Session, run: Run | None):
    """Resolve the actual parent chain, never a model-supplied team."""
    if not run or (not run.parent_run_id and not run.conversation_id):
        return None
    root, session = workspace_context(db, run)
    if not session.team_id:
        return None
    managed_scope(db, run.id, run.agent_id)
    return session


def workspace_tools(name: str, session: Conversation | None, run: Run, agent: Agent) -> bool:
    if not session:
        return True
    if name in DISPATCH:
        return run.id is not None and not run.parent_run_id and session.agent_id == agent.id
    if name in NAMES:
        if session.workspace_grants is not None and name in {EDIT, WRITE}:
            return agent.local_directory_access == "edit"
        return True
    return (
        name not in local_catalog.TOOLS
        and name not in scoped.TOOLS
        and not name.startswith(("local_directory.", "workspace.", "shell.", "git.", "code.", "database."))
    )


def workspace_driver(db: Session, run_id: str, agent_id: str | None):
    scope = managed_scope(db, run_id, agent_id)
    _, conversation = workspace_context(db, db.get(Run, run_id))
    grants = conversation.workspace_grants
    if grants is None:
        return scope
    team = db.get(Team, conversation.team_id)
    if team is None or agent_id not in grants or grants != desktop_binding(db, team):
        raise AppError(ErrorCode.POLICY_DENIED, "工作目录授权或团队编制已变化，请新建协作会话。", status_code=403)
    agent = db.get(Agent, agent_id)
    writable = agent is not None and agent.local_directory_access == "edit"
    return DesktopWorkspace(grants[agent_id], writable)


def workspace_search(workspace, args):
    matches = []
    scanned = 0
    skipped = 0
    paths = workspace.paths()
    query = args.get("query")
    pattern = args["pattern"]
    for path in paths[:500]:
        if not (
            fnmatch.fnmatchcase(path, pattern)
            or (pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:]))
        ):
            continue
        if not query:
            matches.append({"path": path})
        else:
            if scanned >= 100:
                return {"matches": matches, "truncated": True, "skipped": skipped}
            scanned += 1
            try:
                text = workspace.read(path).decode()
            except (UnicodeError, AppError):
                skipped += 1
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if query in line:
                    matches.append({"path": path, "line": number, "text": line[:300]})
                    if len(matches) >= 100:
                        break
        if len(matches) >= 100:
            break
    return {"matches": matches, "truncated": len(paths) > 500 or len(matches) >= 100, "skipped": skipped}


@contextmanager
def file_lock(path):
    # A fixed lock pool bounds the number of files. Stable across processes.
    slot = int(hashlib.sha256(path.casefold().encode()).hexdigest(), 16) % len(_locks)
    folder = Path(settings.artifact_dir) / ".workspace-locks"
    folder.mkdir(parents=True, exist_ok=True)
    with _locks[slot], (folder / str(slot)).open("a+b") as handle:
        if os.name == "nt":
            msvcrt = _load_msvcrt()

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl = _load_fcntl()

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def file_revision(workspace, path):
    if isinstance(workspace, DesktopWorkspace):
        root, _ = _directory_snapshot(grant_key=workspace.grant)
        if not root.joinpath(*_file_parts(_path(path))).exists():
            return "missing"
    try:
        return hashlib.sha256(workspace.read(path)).hexdigest()
    except AppError as exc:
        if exc.code == ErrorCode.NOT_FOUND:
            return "missing"
        raise


def workspace_edit(workspace, name, args):
    path = _path(args["path"])
    with file_lock(path):
        expected = args.get("expected_sha256")
        if expected and file_revision(workspace, path) != expected:
            raise AppError(
                ErrorCode.CONFLICT, "文件已由其他成员修改。请重新读取最新内容、合并修改后再保存。", status_code=409
            )
        if name == EDIT:
            original = workspace.read(path).decode()
            if original.count(args["old"]) != 1:
                raise AppError(ErrorCode.CONFLICT, "替换片段必须唯一匹配，请先读取最新文件。", status_code=409)
            data = original.replace(args["old"], args["new"], 1).encode()
        else:
            data = (
                base64.b64decode(args["text"], validate=True)
                if args.get("encoding") == "base64"
                else args["text"].encode()
            )
        return workspace.write(path, data), hashlib.sha256(data).hexdigest()


def workspace_delivery(db, run_id, invocation_id, path, body):
    with tempfile.TemporaryDirectory() as directory:
        filename = Path(_path(path)).name
        source = Path(directory) / filename
        source.write_bytes(body)
        rows = ArtifactStore(db).persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=DELIVER,
            artifacts=[CollectedArtifact(filename, source, len(body), hashlib.sha256(body).hexdigest())],
        )
    if not rows:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "文件未能保存到产物中心", status_code=422)
    return run_deliver_tool(db, {"artifact_id": rows[0].id})


def check_output_access(db, run_id, offered):
    run = db.get(Run, run_id)
    agent = db.get(Agent, run.agent_id)
    tool = ToolRegistry(db).get_enabled(WRITE)
    decision = PolicyEngine(db).evaluate_tool(agent_id=agent.id, tool=tool)
    if (
        tool.execution_type != "builtin"
        or not decision.allowed
        or tool.requires_approval
        or decision.approval_flow_id
        or tool.approval_flow_id
        or not permits(agent, WRITE)
        or (offered is not None and WRITE not in offered)
        or not workspace_tools(WRITE, workspace_access(db, run), run, agent)
    ):
        raise AppError(ErrorCode.POLICY_DENIED, "沙箱回写需要独立的工作区写权限且不能跳过审批", status_code=403)


async def managed_action(
    scope, name: str, args: dict, *, db=None, run_id=None, invocation_id=None, offered=None
) -> dict:
    workspace = await asyncio.to_thread(ManagedWorkspace, scope) if isinstance(scope, str) else scope
    result = {"backend": workspace.backend}
    if name == LIST:
        paths = await asyncio.to_thread(workspace.paths)
        return {**result, "files": paths[:500], "truncated": len(paths) > 500}
    if name == SEARCH:
        return {**result, **await asyncio.to_thread(workspace_search, workspace, args)}
    try:
        if name in {READ, DELIVER}:
            body = await asyncio.to_thread(workspace.read, args["path"])
            if name == DELIVER:
                return {
                    **result,
                    "sha256": hashlib.sha256(body).hexdigest(),
                    **workspace_delivery(db, run_id, invocation_id, args["path"], body),
                }
            encoded = args.get("encoding") == "base64"
            return {
                **result,
                "sha256": hashlib.sha256(body).hexdigest(),
                "path": args["path"],
                "text": base64.b64encode(body).decode() if encoded else body.decode(),
            }
        if name in {WRITE, EDIT}:
            if db is not None and run_id and "expected_sha256" not in args:
                previous = db.scalar(
                    select(ToolInvocation.result)
                    .where(
                        ToolInvocation.run_id == run_id,
                        ToolInvocation.status == "succeeded",
                        ToolInvocation.tool_name.in_([READ, WRITE, EDIT]),
                        ToolInvocation.arguments["path"].as_string() == args["path"],
                    )
                    .order_by(ToolInvocation.started_at.desc())
                    .limit(1)
                )
                expected = (previous or {}).get("sha256")
                if not expected and name == WRITE and workspace_access(db, db.get(Run, run_id)):
                    expected = "missing"
                args = {**args, "expected_sha256": expected}
            size, digest = await asyncio.to_thread(workspace_edit, workspace, name, args)
            return {**result, "path": args["path"], "bytes": size, "sha256": digest}
    except (UnicodeError, ValueError) as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "文件编码不匹配，请检查 UTF-8 或 base64 内容", status_code=422
        ) from exc
    if name != RUN or not offline_executor_available():
        raise AppError(ErrorCode.POLICY_DENIED, "请先启用离线 Docker 或 gVisor 执行器", status_code=403)
    output = _path(args["output"]) if args.get("output") else None
    if output:
        check_output_access(db, run_id, offered)
        output_version = await asyncio.to_thread(file_revision, workspace, output)
    files = {}
    total = 0
    for path in args["files"]:
        body = await asyncio.to_thread(workspace.read, path)
        total += len(body)
        if total > 32 * 1024 * 1024:
            raise AppError(ErrorCode.VALIDATION_ERROR, "沙箱输入超过 32 MiB", status_code=422)
        files[path] = body
    project = None
    if db is not None and run_id and isinstance(scope, str):
        root, conversation = workspace_context(db, db.get(Run, run_id))
        project = db.get(TeamProject, conversation.id)
        if project:
            if project.owner != team_profile(db, conversation.team_id, root.key_id).id:
                raise AppError(ErrorCode.POLICY_DENIED, "项目凭据不匹配", status_code=403)
            check_output_access(db, run_id, offered)
            files = {**await asyncio.to_thread(restore_project, project.files), **files}
            if sum(map(len, files.values())) > 32 * 1024 * 1024:
                raise AppError(ErrorCode.VALIDATION_ERROR, "合并后的项目超过 32 MiB", status_code=422)
    execution = await run_snapshot(files, args["script"], output=output, persistent=project is not None)
    if project and "_project" in execution:
        version = project.revision
        db.expire_all()
        check_output_access(db, run_id, offered)
        if workspace_driver(db, run_id, db.get(Run, run_id).agent_id) != scope or project.revision != version:
            raise AppError(ErrorCode.CONFLICT, "项目已变化，未覆盖其他成员的修改", status_code=409)
        project.files = execution.pop("_project")
        try:
            db.flush()
        except StaleDataError as exc:
            db.rollback()
            raise AppError(ErrorCode.CONFLICT, "项目已由其他成员更新，请重新读取", status_code=409) from exc
        execution["project_revision"] = project.revision
    if output and "_output_bytes" in execution:
        body = execution.pop("_output_bytes")
        db.flush()
        db.expire_all()
        check_output_access(db, run_id, offered)
        current = workspace_driver(db, run_id, db.get(Run, run_id).agent_id)
        if (isinstance(scope, str) and current != scope) or (
            not isinstance(scope, str) and getattr(current, "grant", None) != scope.grant
        ):
            raise AppError(ErrorCode.POLICY_DENIED, "工作区已变化，未回写文件", status_code=403)
        await asyncio.to_thread(
            workspace_edit,
            workspace,
            WRITE,
            {
                "path": output,
                "text": base64.b64encode(body).decode(),
                "encoding": "base64",
                "expected_sha256": output_version,
            },
        )
        execution["output"] = output
    return {**result, **execution}
