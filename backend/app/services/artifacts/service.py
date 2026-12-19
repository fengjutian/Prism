"""执行器产物：从工作目录收集、落盘、登记与读取。

安全性质：

- 只接受 `<workspace>/output/` 下的普通文件，符号链接一律不读；
- 产物路径必须是相对路径，且解析后仍在 output 目录内（防 `../` 穿越）；
- 新产物按「租户 / 会话 id / 调用 id / 相对路径」拼路径；历史产物兼容旧布局；
- 落盘与读取走存储后端（`app/services/storage/`），默认的本地实现与抽象化
  之前逐字节一致：同样的目录布局、同样的文件字节、同样的 sha256；
- 落盘时顺带建**内容索引**（`services/artifact_index.py`）：产物正文要能搜到，
  而文件可能已经被写进远端存储，索引只能在落盘那一刻做；
- 大小以宿主机重新读取的结果为准，执行器上报的清单只当索引。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.core.security import Principal
from app.core.tenancy import current_tenant
from app.models.entities import Conversation, Run, ToolArtifact, ToolInvocation, now_utc
from app.services.artifacts import index as artifact_index
from app.services.execution.executor_client import ExecutorArtifact
from app.services.governance import abac, sensitivity
from app.services.storage.base import StorageError
from app.services.storage.keys import safe_relative_path
from app.services.storage.registry import get_storage_backend


def artifact_conversation_filter(db: Session, principal: Principal | None):
    visible = abac.conversation_read_filter(db, principal, Conversation.id)
    if not visible:
        return ()
    run = select(Run.id).where(
        Run.id == ToolArtifact.run_id, Run.tenant_id == ToolArtifact.tenant_id,
    )
    invocation = select(ToolInvocation.id).where(
        ToolInvocation.id == ToolArtifact.invocation_id,
        ToolInvocation.tenant_id == ToolArtifact.tenant_id,
    )
    visible_ids = select(Conversation.id).where(
        Conversation.tenant_id == ToolArtifact.tenant_id, *visible,
    ).correlate(ToolArtifact)
    # Both records may carry a conversation reference. Require authorization
    # for each available source, and hide artifacts with no remaining lineage.
    return (
        or_(run.exists(), invocation.exists()),
        ~run.where(Run.conversation_id.is_not(None), Run.conversation_id.not_in(visible_ids)).exists(),
        ~invocation.where(
            ToolInvocation.conversation_id.is_not(None),
            ToolInvocation.conversation_id.not_in(visible_ids),
        ).exists(),
    )


def can_read_artifact(db: Session, artifact: ToolArtifact) -> bool:
    principal = principal_var.get()
    conditions = artifact_conversation_filter(db, principal)
    if conditions and db.scalar(
        select(ToolArtifact.id).where(ToolArtifact.id == artifact.id, *conditions)
    ) is None:
        return False
    if principal is None:
        return not settings.abac_enabled or not abac.load_rules(
            db, resource_type="artifact", action="read"
        )
    return abac.decide(
        db, principal, action="read", resource_type="artifact", resource=artifact
    ).allowed

logger = logging.getLogger(__name__)

_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class CollectedArtifact:
    """已经在宿主机上校验过的产物。"""

    relative_path: str
    source: Path
    size: int
    sha256: str


def artifact_root() -> Path:
    return Path(settings.artifact_dir).expanduser().resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_from_workspace(
    workspace: Path, manifest: list[ExecutorArtifact]
) -> list[CollectedArtifact]:
    """按执行器清单，从 `<workspace>/output` 收集并校验产物。"""
    output_root = (workspace / "output").resolve()
    if not output_root.is_dir():
        return []

    collected: list[CollectedArtifact] = []
    seen: set[str] = set()
    for item in manifest:
        relative = safe_relative_path(item.path)
        if relative is None:
            logger.warning(
                "artifact path rejected", extra={"fields": {"path": item.path[:200]}}
            )
            continue
        if relative in seen:
            # 清单可能重复上报同一个路径；数据库有唯一约束，这里先去重。
            continue
        seen.add(relative)
        try:
            resolved = (output_root / relative).resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_relative_to(output_root) or not resolved.is_file():
            logger.warning(
                "artifact escaped output dir",
                extra={"fields": {"path": item.path[:200]}},
            )
            continue
        try:
            size = resolved.stat().st_size
            if size != item.size:
                # 清单与磁盘不一致时不接受：宁可少一个产物，也不登记不可信的大小。
                logger.warning(
                    "artifact size mismatch",
                    extra={
                        "fields": {"path": relative, "manifest": item.size, "actual": size}
                    },
                )
                continue
            if (
                settings.executor_max_artifact_bytes
                and size > settings.executor_max_artifact_bytes
            ):
                logger.warning(
                    "artifact too large", extra={"fields": {"path": relative, "size": size}}
                )
                continue
            sha256 = _sha256(resolved)
        except OSError:
            # 容器以非 root 写入时可能出现宿主机读不了的文件（权限位过窄），跳过即可。
            logger.warning(
                "artifact unreadable", extra={"fields": {"path": relative}}
            )
            continue
        collected.append(
            CollectedArtifact(
                relative_path=relative,
                source=resolved,
                size=size,
                sha256=sha256,
            )
        )
    return collected


class ArtifactStore:
    """把本次调用的产物复制进持久目录并写入数据库。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    @property
    def db(self) -> Session:
        return self._db

    def resolve_input(self, artifact_id: str) -> Path | None:
        """把产物 id 还原成宿主机路径。

        租户隔离靠 ORM 过滤：别的租户的 artifact_id 在这里查不到，
        因此输入挂载不可能拿到别人的文件。
        """
        artifact = self._db.get(ToolArtifact, artifact_id)
        if artifact is None or not can_read_artifact(self._db, artifact):
            return None
        return stored_path(artifact)

    def persist(
        self,
        *,
        invocation_id: str,
        run_id: str,
        tool_name: str,
        artifacts: list[CollectedArtifact],
    ) -> list[ToolArtifact]:
        if not artifacts:
            return []

        tenant = current_tenant()
        backend = get_storage_backend()
        run = self._db.get(Run, run_id)
        agent_id = run.agent_id if run is not None else None
        conversation_id = run.conversation_id if run is not None else None
        total = 0
        rows: list[ToolArtifact] = []
        # 产物正文索引的原料：落盘那一刻文件还在本机（远端存储/WebDAV 上
        # 查询时是读不到的），所以正文必须在这里读出来。
        sources: list[Path] = []

        for item in artifacts:
            if total + item.size > settings.executor_max_total_artifact_bytes:
                logger.warning(
                    "artifact budget exhausted",
                    extra={
                        "fields": {
                            "invocation_id": invocation_id,
                            "skipped": item.relative_path,
                        }
                    },
                )
                break
            # Agent 产物先按 Agent、再按会话分目录；系统调用保留旧布局。
            if agent_id:
                prefix = f"{tenant}/agents/{agent_id}"
                if conversation_id:
                    prefix = f"{prefix}/{conversation_id}"
            else:
                prefix = f"{tenant}/{conversation_id}" if conversation_id else tenant
            key = f"{prefix}/{invocation_id}/{item.relative_path}"
            try:
                backend.write_from(key, item.source)
            except StorageError:
                # 越界的 key 由后端挡下（本地实现做 resolve + 包含性复检）。
                logger.warning(
                    "artifact path escaped storage root",
                    extra={"fields": {"path": item.relative_path[:200]}},
                )
                continue
            row = ToolArtifact(
                invocation_id=invocation_id,
                run_id=run_id,
                agent_id=agent_id,
                conversation_id=conversation_id,
                tool_name=tool_name,
                path=item.relative_path,
                size_bytes=item.size,
                sha256=item.sha256,
                # 产物继承本次运行的级别：运行读过 L3 文档，它产出的文件同样是 L3。
                # 取 run 上下文而不是工具参数，避免「工具忘了声明」变成降级通道。
                sensitivity=sensitivity.effective(sensitivity.run_level()),
                created_at=now_utc(),
            )
            self._db.add(row)
            rows.append(row)
            sources.append(item.source)
            total += item.size

        if rows:
            # 让调用方拿到 id（响应里要回给模型/前端）。
            self._db.flush()
            # 产物内容索引：**必须在落盘时建**——文件可能已经被写进远端
            # StorageBackend / WebDAV，查询时现读拿不到正文。
            # 索引失败不影响产物本身（内部已兜住异常）。
            for row, source in zip(rows, sources, strict=True):
                artifact_index.index_artifact(self._db, artifact=row, source=source)
        return rows


def artifact_storage_key(artifact: ToolArtifact) -> str | None:
    """返回产物存储 key；兼容没有会话字段的历史产物。"""
    relative = safe_relative_path(artifact.path)
    if relative is None:
        return None
    if artifact.agent_id:
        prefix = f"{artifact.tenant_id}/agents/{artifact.agent_id}"
        if artifact.conversation_id:
            prefix = f"{prefix}/{artifact.conversation_id}"
    else:
        prefix = (
            f"{artifact.tenant_id}/{artifact.conversation_id}"
            if artifact.conversation_id
            else artifact.tenant_id
        )
    return f"{prefix}/{artifact.invocation_id}/{relative}"


def stored_path(artifact: ToolArtifact) -> Path | None:
    """把数据库记录还原成宿主机上的真实路径。

    包含性校验交给存储后端（本地实现就是 `resolve()` + 落在根目录之内），
    这里只负责把库里的相对路径还原成 key。
    """
    key = artifact_storage_key(artifact)
    if key is None:
        return None
    try:
        candidate = get_storage_backend().materialize(key)
    except StorageError:
        return None
    if not candidate.is_file():
        return None
    return candidate


# 输入挂载：容器内 /workspace 下的目标路径
MAX_INPUT_TARGET = 200
MAX_INPUTS = 16


def safe_input_target(raw: str) -> str | None:
    """输入文件在容器里的目标路径必须是 /workspace 下的安全相对路径。

    与 Rust 侧 `check_input_target` 同一套规则：两边都校验，
    一边被绕过时另一边仍然拦得住。
    """
    if not isinstance(raw, str):
        return None
    target = raw.strip().replace("\\", "/")
    if not target or len(target) > MAX_INPUT_TARGET:
        return None
    if target.startswith("/") or ":" in target:
        return None
    parts = target.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    # 产物目录是执行器收集产物的地方，不允许被输入挂载遮住
    if parts[0] == "output":
        return None
    return "/".join(parts)


def _resolve_skill_mount(
    value: str,
    *,
    db: Session | None,
    agent_id: str | None,
) -> Path:
    """解析 `skill_name:relative/path` 形式的技能包模板挂载。"""
    from app.models.entities import Agent, Skill

    if db is None or not agent_id:
        raise AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, "技能包模板挂载需要 Agent 上下文", status_code=422)
    skill_name, separator, relative = value.partition(":")
    if not separator or not skill_name.strip() or not relative.strip():
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID,
            "技能包模板参数格式应为 skill_name:relative/path",
            status_code=422,
        )
    skill = db.scalar(select(Skill).where(Skill.name == skill_name.strip()))
    if skill is None:
        raise AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, f"技能不存在：{skill_name.strip()}", status_code=422)
    agent = db.get(Agent, agent_id)
    if agent is None or skill.name not in (agent.skill_names or []):
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID,
            f"当前 Agent 未绑定技能 {skill.name}，不能挂载其模板",
            status_code=422,
        )
    package_dir = safe_relative_path(skill.package_dir or "")
    relative_path = safe_relative_path(relative.strip())
    if not package_dir or not relative_path:
        raise AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, "技能包模板路径不合法", status_code=422)
    key = f"{package_dir}/{relative_path}"
    try:
        path = get_storage_backend().materialize(key)
    except StorageError:
        raise AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, "技能包模板文件不可读", status_code=422) from None
    if not path.is_file():
        raise AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, "技能包模板文件不存在", status_code=422)
    return path


def resolve_input_mounts(
    store: ArtifactStore,
    config: dict[str, Any],
    arguments: dict[str, Any],
    *,
    db: Session | None = None,
    agent_id: str | None = None,
) -> list[dict[str, str]]:
    """把工具 config 里的 `inputs` 声明解析成具体挂载。

    声明形如::

        "inputs": [{"argument": "file_id", "target": "input/data.csv", "required": true}]

    `argument` 是工具参数名，模型把**产物 id** 放在这个参数里；
    `target` 是容器内 /workspace 下的相对路径。

    来源只能是**当前租户登记过的产物**——挂载任意宿主机路径等于把宿主机的
    文件系统交出去，所以这里只认数据库里的产物记录。
    """
    declarations = config.get("inputs")
    if not declarations:
        return []
    if not isinstance(declarations, list):
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID,
            "config.inputs 必须是数组",
            status_code=422,
        )
    if len(declarations) > MAX_INPUTS:
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID,
            f"config.inputs 最多 {MAX_INPUTS} 项",
            status_code=422,
        )

    mounts: list[dict[str, str]] = []
    for item in declarations:
        if not isinstance(item, dict):
            raise AppError(
                ErrorCode.TOOL_ARGUMENTS_INVALID,
                "config.inputs 的每一项必须是对象",
                status_code=422,
            )
        argument = str(item.get("argument") or "")
        target = safe_input_target(str(item.get("target") or ""))
        required = bool(item.get("required"))
        if not argument or target is None:
            raise AppError(
                ErrorCode.TOOL_ARGUMENTS_INVALID,
                "config.inputs 的每一项都要有 argument 与合法的 target",
                status_code=422,
            )

        value = arguments.get(argument)
        if value is None or (isinstance(value, str) and not value.strip()):
            if required:
                raise AppError(
                    ErrorCode.TOOL_ARGUMENTS_INVALID,
                    f"缺少输入文件参数 {argument}",
                    status_code=422,
                )
            continue

        artifact_id = str(value).strip()
        mounted: Path | None
        if str(item.get("source") or "artifact") == "skill":
            mounted = _resolve_skill_mount(artifact_id, db=db, agent_id=agent_id)
        else:
            mounted = store.resolve_input(artifact_id)
        if mounted is None:
            # 不区分"不存在"和"属于别的租户"：跨租户时不该泄露是否存在
            raise AppError(
                ErrorCode.TOOL_ARGUMENTS_INVALID,
                f"输入产物 {artifact_id} 不存在或不可用",
                status_code=422,
            )
        mounts.append({"source": str(mounted), "target": target})
    return mounts
