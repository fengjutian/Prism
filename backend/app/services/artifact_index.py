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

跨租户隔离是硬要求：ORM 层（知识库、文档）靠 `with_loader_criteria` 强制过滤；
FTS5 虚表不在 ORM 里，**必须自己带 `tenant_id` 条件**——
所有查询都同时 join `tool_artifacts` 并按租户过滤，产物被删掉后也不会留下孤儿命中。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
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

# FTS5 不可用时置 False（SQLite 没编 FTS5 时降级成纯子串匹配）。
_fts_available: bool | None = None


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
        if already_indexed(db, artifact.id):
            return False
        text = _extract_text(artifact, source)
        if not text:
            return False
        _write_fts_row(db, artifact=artifact, text=text)
    except Exception:  # noqa: BLE001 - 索引失败不能影响产物落盘
        logger.warning(
            "artifact content index failed",
            exc_info=True,
            extra={"fields": {"artifact_id": artifact.id, "path": artifact.path[:200]}},
        )
        return False
    _write_document(db, artifact=artifact, text=text)
    return True


def remove_artifact(db: Session, artifact_id: str) -> None:
    """删掉一个产物的索引行（产物被清理时调用）。"""
    if not _ensure_fts_table(db):
        return
    try:
        db.connection().exec_driver_sql(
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


def already_indexed(db: Session, artifact_id: str) -> bool:
    """这个产物是不是已经建过索引（重试时不重复建）。"""
    if not _ensure_fts_table(db):
        return False
    row = (
        db.connection()
        .exec_driver_sql(
            "SELECT 1 FROM artifact_fts WHERE artifact_id = ? LIMIT 1",
            (artifact_id,),
        )
        .fetchone()
    )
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


def _write_fts_row(db: Session, *, artifact: ToolArtifact, text: str) -> None:
    """写全文索引行（先删后插，重复索引不会留两份）。"""
    if not _ensure_fts_table(db):
        return
    connection = db.connection()
    connection.exec_driver_sql(
        "DELETE FROM artifact_fts WHERE artifact_id = ?", (artifact.id,)
    )
    connection.exec_driver_sql(
        "INSERT INTO artifact_fts (artifact_id, tenant_id, path, tool_name, body) "
        "VALUES (?, ?, ?, ?, ?)",
        (artifact.id, artifact.tenant_id, artifact.path, artifact.tool_name, text),
    )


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


def _fts_table_exists(db: Session) -> bool:
    """FTS5 虚表在不在。

    搜索是**读路径**：表不在就返回「没有命中」，**不建表**——
    在读请求里写库会拿写锁，表建出来也可能随事务回滚掉。
    """
    if _fts_available is False:
        return False
    try:
        exists = (
            db.connection()
            .exec_driver_sql(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'artifact_fts' LIMIT 1"
            )
            .fetchone()
        )
    except Exception:  # noqa: BLE001 - 查不到就当没有
        return False
    return exists is not None


def _ensure_fts_table(db: Session) -> bool:
    """确保 FTS5 虚表存在（只在**写**路径调用）。返回 False 表示没有 FTS5。

    先查 `sqlite_master` 而不是每次都发 DDL：`IF NOT EXISTS` 虽然不写盘，
    也要拿 schema 读锁，而索引是热路径。
    """
    global _fts_available
    if _fts_available is False:
        return False
    if _fts_table_exists(db):
        _fts_available = True
        return True
    try:
        db.connection().exec_driver_sql(_CREATE_FTS)
    except Exception:  # noqa: BLE001 - 没编 FTS5 的 SQLite 走降级
        logger.warning(
            "fts5 unavailable, artifact content index disabled", exc_info=True
        )
        _fts_available = False
        return False
    _fts_available = True
    return True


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
    if not text or not _fts_table_exists(db):
        return []
    pattern = "%" + _escape_like(text) + "%"
    rows = (
        db.connection()
        .exec_driver_sql(
            "SELECT f.artifact_id, f.path, f.tool_name, f.body, a.created_at "
            "FROM artifact_fts f JOIN tool_artifacts a ON a.id = f.artifact_id "
            "WHERE a.tenant_id = ? AND lower(f.body) LIKE lower(?) ESCAPE '\\' "
            "ORDER BY a.created_at DESC, a.id LIMIT ?",
            (current_tenant(), pattern, int(limit)),
        )
        .fetchall()
    )
    return [
        ArtifactContentHit(
            artifact_id=row[0],
            path=row[1],
            tool_name=row[2],
            snippet=snippet(row[3], text),
            created_at=row[4],
        )
        for row in rows
    ]


def search_by_fts(
    db: Session, query: str, *, limit: int = 12
) -> list[ArtifactContentHit]:
    """FTS5 召回：多词查询按「词都出现」匹配，**不要求相邻**。

    这是子串匹配补不上的那一半：正文里「季度 … 营收」中间隔着一堆别的词，
    子串匹配找不到，FTS5 找得到。
    """
    text = (query or "").strip()
    if not text or not fts_enabled() or not _fts_table_exists(db):
        return []
    expression = _fts_expression(text)
    if expression is None:
        return []
    rows = (
        db.connection()
        .exec_driver_sql(
            "SELECT artifact_fts.artifact_id, artifact_fts.path, artifact_fts.tool_name, "
            "artifact_fts.body, a.created_at "
            "FROM artifact_fts JOIN tool_artifacts a ON a.id = artifact_fts.artifact_id "
            "WHERE a.tenant_id = ? AND artifact_fts MATCH ? "
            "ORDER BY a.created_at DESC, a.id LIMIT ?",
            (current_tenant(), expression, int(limit)),
        )
        .fetchall()
    )
    return [
        ArtifactContentHit(
            artifact_id=row[0],
            path=row[1],
            tool_name=row[2],
            snippet=snippet(row[3], text),
            created_at=row[4],
        )
        for row in rows
    ]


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
