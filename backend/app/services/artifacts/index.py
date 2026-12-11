"""产物内容索引：让产物的**正文**也能被搜到。

背景：工作区搜索原来只搜产物的元数据（`path` + `tool_name`），
产物里写了什么搜不到——哪怕正文里就写着「采购上限十万元」。

本模块负责两件事：

1. **在落盘时建索引**：产物文件可能放在远端 StorageBackend / WebDAV 上，
   查询时现读拿不到内容，所以索引必须在 `ArtifactStore.persist` 里做
   （那时文件还在本机）。
2. **两条召回并存**：子串匹配（`LIKE`）与 SQLite FTS5 全文索引。
   两者的召回特性**不同**，刻意不互相替换：
   - 子串匹配对中文和短查询更友好（中文没有空格，FTS5 的分词器会把
     一整段中文当成一个 token，短查询更是切不出东西）；
   - FTS5 负责长查询——多词且不相邻的查询，子串匹配找不到，FTS5 能找到。

索引落点有两层，缺一不可：

- ``artifact_fts``（FTS5 虚表）：正文 ↔ 产物的映射与全文索引。
  产物 id 直接存在表里，查询时不用再猜「这份文档对应哪个产物」。
- 系统知识库（`KnowledgeBase.is_system=True`，每租户一个）：
  正文以 `KnowledgeDocument` 的身份入库存，切块 + 向量都复用现成机制，
  于是「产物内容检索」=「对系统产物库做知识库检索」——
  引用标注、读取门、向量检索全部现成。
  系统库**不出现在用户的知识库列表里**（靠 `is_system` 过滤），但检索照常。

跨租户隔离是硬要求：ORM 层（知识库、文档、产物）靠 `with_loader_criteria` 强制过滤；
FTS5 索引不在 ORM 里，**必须自己带 `tenant_id` 条件**，并且再用 ORM 复核一遍
（产物行还在不在、本租户是不是它）——两道过滤都过了才算命中。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.core.tenancy import current_tenant
from app.models.entities import KnowledgeBase, KnowledgeDocument, ToolArtifact
from app.services.knowledge_base import parsing
from app.services.knowledge_base.index_jobs import DOC_READY
from app.services.knowledge_base.knowledge import replace_document_chunks

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 开关
# ---------------------------------------------------------------------------
# 模块级开关：关掉之后**产物搜索行为逐字节不变**（仍然只搜路径 + 工具名）。
# 接线到 config 之后（见 index_enabled / fts_enabled），settings 优先；
# 还没接线的环境用这里的默认值。
INDEX_ENABLED = True
FTS_ENABLED = True

SYSTEM_BASE_NAME = "产物索引（系统）"
SYSTEM_BASE_DESCRIPTION = (
    "执行器产物的内容索引。由系统自动维护，不在知识库列表里展示，但检索照常。"
)

# FTS5 虚表：只有 `body`（正文）进索引，其余列都是 UNINDEXED 的附属信息。
# 这么设计是为了让「按产物 id 过滤」变成普通的等值条件，而不是全文匹配。
_CREATE_FTS = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS artifact_fts USING fts5("
    "artifact_id UNINDEXED, tenant_id UNINDEXED, path UNINDEXED, "
    "tool_name UNINDEXED, body)"
)

# 查询词切词：与 FTS5 的 unicode61 分词器对齐（按「非字母非数字」切，
# 下划线也算分隔符），所以「查询词」和「正文」用的是同一套切法。
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)

# FTS5 不可用时置 False（SQLite 没编 FTS5 时整个内容索引停用）。
_fts_supported: bool | None = None
_fts_engine: Engine | None = None


def index_enabled() -> bool:
    """是否给产物建内容索引。关掉后搜索行为与加索引之前逐字节一致。"""
    return bool(getattr(settings, "artifact_index_enabled", INDEX_ENABLED))


def fts_enabled() -> bool:
    """是否启用 FTS5 召回。关掉后退回纯子串匹配。"""
    return bool(getattr(settings, "artifact_fts_enabled", FTS_ENABLED))


@dataclass(frozen=True)
class ArtifactContentHit:
    """产物正文里的一条命中。"""

    artifact_id: str
    path: str
    tool_name: str
    snippet: str
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# FTS5 索引库（独立文件）
# ---------------------------------------------------------------------------


def fts_db_path() -> Path:
    """FTS5 索引文件的位置：主库旁边的独立文件。

    **为什么不在主库里**：FTS5 会连带建 4~6 张影子表
    （`artifact_fts_content` / `_data` / `_idx` / `_docsize` / `_config`），
    而迁移漂移检查（`backend/tests/platform/test_migrations.py`）要求主库的表结构与
    ORM 模型**完全一致**，多出来的表会被判成漂移；下一次
    `alembic revision --autogenerate` 还会顺手把它们 DROP 掉。

    索引是**派生数据**，放独立文件里最省事：删掉这个文件就等于清空索引，
    主库结构一点不脏。
    """
    raw = settings.database_url
    if settings.is_sqlite:
        prefix = "sqlite:///"
        if raw.startswith(prefix):
            raw = raw[len(prefix) :]
        raw = raw.split("?", 1)[0]
        if not raw or raw == ":memory:":
            # 内存库没有「旁边」可言：退回产物目录。
            base = Path(settings.artifact_dir).expanduser()
        else:
            base = Path(raw).expanduser().parent
    else:
        # 主库在服务端（MySQL / PostgreSQL）时没有「库文件旁边」可言：
        # 索引本身仍是本地 SQLite 文件，落在产物目录里。
        base = Path(settings.artifact_dir).expanduser()
    return (base / "artifact_fts.db").resolve()


def _fts_engine_instance() -> Engine:
    """FTS5 索引库自己的引擎（与主库的引擎完全独立）。"""
    global _fts_engine
    if _fts_engine is None:
        path = fts_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            f"sqlite:///{path.as_posix()}",
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
        )

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection, connection_record) -> None:  # noqa: ANN001
            """与主库同一套 pragma：WAL + 忙等，避免读写互相卡死。"""
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

        _fts_engine = engine
    return _fts_engine


def _fts_table_exists() -> bool:
    """FTS5 虚表在不在。

    搜索是**读路径**：表不在就返回「没有命中」，**不建表**——
    建表是写操作，不该在读请求里发生。
    """
    global _fts_supported
    if _fts_supported is False:
        return False
    try:
        with _fts_engine_instance().connect() as connection:
            row = connection.exec_driver_sql(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'artifact_fts' LIMIT 1"
            ).fetchone()
    except Exception:  # noqa: BLE001 - 查不到就当没有
        return False
    _fts_supported = True
    return row is not None


# ---------------------------------------------------------------------------
# 建索引
# ---------------------------------------------------------------------------


def index_artifact(db: Session, *, artifact: ToolArtifact, source: Path) -> bool:
    """给一个产物建内容索引，返回是否真的建了。

    **绝不抛异常**：产物已经落盘成功，索引是锦上添花，
    不能因为解析失败就把整次工具调用搞失败。
    """
    if not index_enabled():
        return False
    try:
        if already_indexed(artifact.id):
            return False
        text = _extract_text(artifact, source)
        if not text:
            return False
        _write_fts_row(artifact=artifact, text=text)
    except Exception:  # noqa: BLE001 - 索引失败不能影响产物落盘
        logger.warning(
            "artifact content index failed",
            exc_info=True,
            extra={"fields": {"artifact_id": artifact.id, "path": artifact.path[:200]}},
        )
        return False
    _write_document(db, artifact=artifact, text=text)
    return True


def remove_artifact(artifact_id: str) -> None:
    """删掉一个产物的索引行（产物被清理时调用）。"""
    try:
        with _fts_engine_instance().begin() as connection:
            connection.exec_driver_sql(
                "DELETE FROM artifact_fts WHERE artifact_id = ?", (artifact_id,)
            )
    except Exception:  # noqa: BLE001 - 清理失败不该影响主流程
        logger.warning(
            "artifact index cleanup failed",
            exc_info=True,
            extra={"fields": {"artifact_id": artifact_id}},
        )


def ensure_system_base(db: Session) -> KnowledgeBase:
    """取本租户的产物索引库，没有就建一个。

    租户隔离靠 ORM 过滤：这里查到的永远是**当前租户**的系统库，
    每个租户各有一个。
    """
    base = db.scalars(
        select(KnowledgeBase).where(KnowledgeBase.is_system.is_(True))
    ).first()
    if base is not None:
        return base
    base = KnowledgeBase(
        name=SYSTEM_BASE_NAME,
        description=SYSTEM_BASE_DESCRIPTION,
        is_system=True,
    )
    db.add(base)
    db.flush()
    return base


def already_indexed(artifact_id: str) -> bool:
    """这个产物是不是已经建过索引（重试时不重复建）。"""
    try:
        with _fts_engine_instance().connect() as connection:
            row = connection.exec_driver_sql(
                "SELECT 1 FROM artifact_fts WHERE artifact_id = ? LIMIT 1",
                (artifact_id,),
            ).fetchone()
    except Exception:  # noqa: BLE001 - 表还没建 = 没建过索引
        return False
    return row is not None


def _extract_text(artifact: ToolArtifact, source: Path) -> str:
    """取出产物正文。取不出来就返回空串（跳过这个产物）。

    **解析器只有一个来源**：复用 `knowledge_base/parsing.py`，
    不另写一份解析逻辑——知识库上传与产物索引对同一个文件的判断必须一致。
    """
    suffix = parsing.suffix_of(artifact.path)
    if suffix not in parsing.SUPPORTED_SUFFIXES:
        # 压缩包、可执行文件这些没有解析器：跳过，不报错
        return ""

    limit = int(settings.knowledge_max_upload_bytes or 0)
    try:
        size = source.stat().st_size
    except OSError:
        return ""
    if limit and size > limit:
        logger.info(
            "artifact too large to index",
            extra={"fields": {"path": artifact.path[:200], "size": size}},
        )
        return ""

    try:
        data = source.read_bytes()
    except OSError:
        return ""

    try:
        return parsing.extract_text(artifact.path, data)
    except parsing.NeedsOcrError:
        # 图片 / 扫描件没有文本层：跳过（以后可以在这里接 OCR）
        logger.info(
            "artifact needs ocr, skipped",
            extra={"fields": {"path": artifact.path[:200]}},
        )
        return ""
    except AppError:
        # 解析器拒绝的类型（伪装成文本的二进制等）：跳过，不报错
        logger.info(
            "artifact not parsable, skipped",
            extra={"fields": {"path": artifact.path[:200]}},
        )
        return ""


def _write_fts_row(*, artifact: ToolArtifact, text: str) -> None:
    """写全文索引行（先删后插，重复索引不会留两份）。"""
    global _fts_supported
    try:
        with _fts_engine_instance().begin() as connection:
            connection.exec_driver_sql(_CREATE_FTS)
            connection.exec_driver_sql(
                "DELETE FROM artifact_fts WHERE artifact_id = ?", (artifact.id,)
            )
            connection.exec_driver_sql(
                "INSERT INTO artifact_fts (artifact_id, tenant_id, path, tool_name, body) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    artifact.id,
                    artifact.tenant_id,
                    artifact.path,
                    artifact.tool_name,
                    text,
                ),
            )
    except Exception:  # noqa: BLE001 - 没编 FTS5 的 SQLite 走降级
        logger.warning(
            "fts5 unavailable, artifact content index disabled", exc_info=True
        )
        _fts_supported = False
        raise


def _write_document(db: Session, *, artifact: ToolArtifact, text: str) -> bool:
    """把正文写成系统库里的一个文档（切块 + 向量都复用现成机制）。"""
    try:
        # 用 SAVEPOINT 包起来：文档写失败只回滚这一段，
        # 不会把同一次事务里已经写好的产物记录一起带走。
        with db.begin_nested():
            base = ensure_system_base(db)
            document = KnowledgeDocument(
                knowledge_base_id=base.id,
                name=artifact.path[:200],
                content=text,
                index_status=DOC_READY,
                # 索引文档继承产物级别：产物正文被检索到，也仍然是同一个级别。
                sensitivity=artifact.sensitivity,
                sensitivity_source="inherited",
                # 反查用：留存清理要靠它找到「这个产物写进系统库的那份索引」，
                # 否则删了产物文件正文仍然可搜。
                source=f"artifact:{artifact.id}",
            )
            db.add(document)
            db.flush()
            replace_document_chunks(db, document, text)
        return True
    except Exception:  # noqa: BLE001 - 索引失败不能影响产物落盘
        logger.warning(
            "artifact document index failed",
            exc_info=True,
            extra={"fields": {"artifact_id": artifact.id, "path": artifact.path[:200]}},
        )
        return False


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------


def search_by_substring(
    db: Session, query: str, *, limit: int = 12
) -> list[ArtifactContentHit]:
    """子串召回：与现有 `icontains` 同一套语义。

    大小写不敏感（ASCII）、`%` 与 `_` 按字面量处理——
    和 `workspace_search` 里其它几类搜索保持一致。
    """
    text = (query or "").strip()
    if not text or not _fts_table_exists():
        return []
    pattern = "%" + _escape_like(text) + "%"
    with _fts_engine_instance().connect() as connection:
        rows = connection.exec_driver_sql(
            "SELECT artifact_id, path, tool_name, body FROM artifact_fts "
            "WHERE tenant_id = ? AND lower(body) LIKE lower(?) ESCAPE '\\' "
            "ORDER BY rowid DESC LIMIT ?",
            (current_tenant(), pattern, int(limit)),
        ).fetchall()
    return _resolve(db, [tuple(row) for row in rows], text)


def search_by_fts(
    db: Session, query: str, *, limit: int = 12
) -> list[ArtifactContentHit]:
    """FTS5 召回：多词查询按「词都出现」匹配，**不要求相邻**。

    这是子串匹配补不上的那一半：正文里「季度 … 营收」中间隔着一堆别的词，
    子串匹配找不到，FTS5 找得到。
    """
    text = (query or "").strip()
    if not text or not fts_enabled() or not _fts_table_exists():
        return []
    expression = _fts_expression(text)
    if expression is None:
        return []
    with _fts_engine_instance().connect() as connection:
        rows = connection.exec_driver_sql(
            "SELECT artifact_id, path, tool_name, body FROM artifact_fts "
            "WHERE tenant_id = ? AND artifact_fts MATCH ? "
            "ORDER BY rowid DESC LIMIT ?",
            (current_tenant(), expression, int(limit)),
        ).fetchall()
    return _resolve(db, [tuple(row) for row in rows], text)


def search_content(
    db: Session, query: str, *, limit: int = 12
) -> list[ArtifactContentHit]:
    """两条召回合并：子串 + FTS5。同一个产物只出现一次。"""
    merged: dict[str, ArtifactContentHit] = {}
    for hit in search_by_substring(db, query, limit=limit):
        merged[hit.artifact_id] = hit
    for hit in search_by_fts(db, query, limit=limit):
        merged.setdefault(hit.artifact_id, hit)
    return list(merged.values())


def _resolve(
    db: Session, rows: list[tuple], query: str
) -> list[ArtifactContentHit]:
    """把 FTS 里的候选落到真实产物上。

    两道过滤：FTS 行自带 `tenant_id`（查的时候已经带上了）；
    这里再用 ORM 复核一遍——**产物行还在不在、是不是本租户的**。
    产物被删掉后不会留下孤儿命中。
    """
    if not rows:
        return []
    artifacts = {
        item.id: item
        for item in db.scalars(
            select(ToolArtifact).where(ToolArtifact.id.in_([row[0] for row in rows]))
        ).all()
    }
    hits: list[ArtifactContentHit] = []
    for artifact_id, _path, _tool_name, body in rows:
        artifact = artifacts.get(artifact_id)
        if artifact is None:
            continue
        hits.append(
            ArtifactContentHit(
                artifact_id=artifact.id,
                path=artifact.path,
                tool_name=artifact.tool_name,
                snippet=snippet(body or "", query),
                created_at=artifact.created_at,
            )
        )
    # 按创建时间倒序（新的在前），与产物搜索的既有排序一致。
    # 用 ISO 字符串比较：SQLite 取出来的时间没有时区信息，
    # 直接比 datetime 容易在「有值 / 没值」之间翻车。
    hits.sort(
        key=lambda hit: (
            hit.created_at.isoformat() if hit.created_at else "",
            hit.artifact_id,
        ),
        reverse=True,
    )
    return hits


def _fts_expression(query: str) -> str | None:
    """把查询词变成 FTS5 的匹配表达式。

    每个词单独加引号：隐含 AND（词都出现即可），
    同时避免用户输入里的 `-` `*` `:` 等字符被当成 FTS5 语法把查询搞坏。
    """
    tokens = _TOKEN.findall(query)
    if not tokens:
        return None
    return " ".join(f'"{token}"' for token in tokens)


def _escape_like(text: str) -> str:
    """`%` `_` `\\` 按字面量处理——与 SQLAlchemy 的 `autoescape=True` 同一套规则。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def snippet(content: str, query: str, *, width: int = 180) -> str:
    """命中片段：尽量落在命中词附近，和消息搜索的摘要是同一套观感。"""
    body = content or ""
    lowered = body.lower()
    position = lowered.find((query or "").lower())
    if position < 0:
        # FTS 命中的是分散的词：找第一个真实出现在正文里的词
        for token in _TOKEN.findall(query or ""):
            position = lowered.find(token.lower())
            if position >= 0:
                break
    if position < 0:
        position = 0
    start = max(0, position - 55)
    end = min(len(body), start + width)
    return ("…" if start else "") + body[start:end] + ("…" if end < len(body) else "")
