"""审计哈希链的外部锚定。

## 补的是哪个洞

哈希链能发现「改一行」「删中间一行」「插一行」，但**删掉尾部**之后剩余链仍然自洽
（第 N 条删掉后，前 N-1 条依旧首尾相连）。锚定把「现在是第几条、链头哈希是什么」
记到链外：

- 本库 `audit_anchors`：能检出「尾部被删」——库里的 head_seq 小于锚定时的 seq 就断了；
- 外部文件 / HTTP 端点：即使有人连库一起改，外部副本仍在，可以对照。

## 锚点表自己也是链

每条锚点带 `prev_anchor_hash` / `anchor_hash`。只改锚点表来掩盖删除，
会破坏锚点之间的链——代价仍然存在。

## 边界（刻意不做）

- **不保证外部介质真的不可变**。本地文件可能被删；要 WORM 语义请把
  `AUDIT_ANCHOR_PATH` 指到对象存储的合规桶/追加-only 卷，或用 `http` 后端
  写到透明日志。本实现只负责「把链头送出去 + 校验拿回来的东西」。
- **不做定时任务调度**。循环在本进程内，多副本会各锚各的（seq 相同会被唯一约束
  挡成 no-op），不构成分布式协调。
- **失败不阻塞业务**。发布失败只把锚点标成 `failed`，由下一轮补发；
  审计写入本身不受影响。
"""

from __future__ import annotations

import hashlib
import json
import logging
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import AuditAnchor, AuditLog, now_utc
from app.services.audit.chain import VerifyReport, verify_chain
from app.services.operations.leader_lease import leader_lease

logger = logging.getLogger(__name__)

STATUS_PENDING = "pending"
STATUS_PUBLISHED = "published"
STATUS_FAILED = "failed"

BACKENDS = ("db", "file", "http", "none")


def _iso(moment: datetime | None) -> str:
    if moment is None:
        return ""
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment.isoformat()


def compute_anchor_hash(
    *,
    prev_anchor_hash: str | None,
    tenant_id: str,
    seq: int,
    entry_hash: str,
    created_at: datetime,
    backend: str,
) -> str:
    material = "|".join(
        [
            prev_anchor_hash or "",
            tenant_id,
            str(seq),
            entry_hash,
            _iso(created_at),
            backend,
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _anchor_path() -> Path:
    if settings.audit_anchor_path:
        return Path(settings.audit_anchor_path)
    artifact_dir = settings.artifact_dir or "./artifacts"
    return Path(artifact_dir) / "audit-anchors.log"


def _publish_file(anchor: AuditAnchor) -> str:
    path = _anchor_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    offset = path.stat().st_size if path.exists() else 0
    record = {
        "tenant_id": anchor.tenant_id,
        "seq": anchor.seq,
        "entry_hash": anchor.entry_hash,
        "prev_anchor_hash": anchor.prev_anchor_hash,
        "anchor_hash": anchor.anchor_hash,
        "anchored_at": _iso(anchor.created_at),
    }
    line = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
        handle.flush()
    return f"{path.as_posix()}#{offset}"


def _publish_http(anchor: AuditAnchor) -> str:
    url = settings.audit_anchor_url
    if not url:
        raise RuntimeError("AUDIT_ANCHOR_URL 未配置")
    payload = json.dumps(
        {
            "tenant_id": anchor.tenant_id,
            "seq": anchor.seq,
            "entry_hash": anchor.entry_hash,
            "prev_anchor_hash": anchor.prev_anchor_hash,
            "anchor_hash": anchor.anchor_hash,
            "anchored_at": _iso(anchor.created_at),
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {settings.audit_anchor_token}"} if settings.audit_anchor_token else {}),
        },
    )
    with urllib.request.urlopen(request, timeout=settings.audit_anchor_http_timeout_seconds) as response:
        if response.status >= 300:
            raise RuntimeError(f"锚定端点返回 {response.status}")
    return url


def _publish(anchor: AuditAnchor) -> None:
    backend = anchor.backend
    try:
        if backend == "file":
            anchor.external_ref = _publish_file(anchor)
        elif backend == "http":
            anchor.external_ref = _publish_http(anchor)
        elif backend == "db":
            anchor.external_ref = ""
        else:
            raise RuntimeError(f"未知锚定后端：{backend}")
    except Exception as exc:
        anchor.status = STATUS_FAILED
        anchor.error = str(exc)[:500]
        logger.warning(
            "audit anchor publish failed",
            extra={"fields": {"seq": anchor.seq, "backend": backend, "error": str(exc)[:200]}},
        )
        return
    anchor.status = STATUS_PUBLISHED
    anchor.error = None
    anchor.published_at = now_utc()


def _latest_anchor(db: Session) -> AuditAnchor | None:
    return db.scalar(select(AuditAnchor).order_by(AuditAnchor.seq.desc(), AuditAnchor.created_at.desc()).limit(1))


def anchor_once(db: Session, *, actor: str = "system") -> AuditAnchor | None:
    """把当前链头锚定一次。没有审计记录或该链头已锚定时返回 None。"""
    latest = db.scalar(select(AuditLog).where(AuditLog.seq.is_not(None)).order_by(AuditLog.seq.desc()).limit(1))
    if latest is None:
        return None
    if latest.seq is None or latest.entry_hash is None:
        # 上面的查询已经用 `WHERE seq IS NOT NULL` 过滤过，能走到这里说明这一行被改过
        # 或者迁移写坏了。宁可拒绝锚定，也不要拿 None 算出一个「合法但错误」的哈希——
        # 那会让审计链悄无声息地断掉，而且事后没人能看出是哪一次锚定出的问题。
        raise AppError(ErrorCode.INTERNAL_ERROR, "审计链头缺少 seq / entry_hash，拒绝锚定", status_code=500)

    existing = db.scalar(
        select(AuditAnchor).where(
            AuditAnchor.seq == latest.seq,
            AuditAnchor.entry_hash == latest.entry_hash,
        )
    )
    if existing is not None:
        # 上次发布失败的话，借这次调用补发
        if existing.status != STATUS_PUBLISHED and existing.backend != "none":
            _publish(existing)
            db.commit()
        return existing

    prev = _latest_anchor(db)
    backend = settings.audit_anchor_backend
    if backend not in BACKENDS:
        logger.warning("未知 AUDIT_ANCHOR_BACKEND=%s，按 db 处理", backend)
        backend = "db"

    created_at = now_utc()
    anchor = AuditAnchor(
        seq=latest.seq,
        entry_hash=latest.entry_hash,
        prev_anchor_hash=prev.anchor_hash if prev is not None else None,
        anchor_hash=compute_anchor_hash(
            prev_anchor_hash=prev.anchor_hash if prev is not None else None,
            tenant_id=current_tenant(),
            seq=latest.seq,
            entry_hash=latest.entry_hash,
            created_at=created_at,
            backend=backend,
        ),
        backend=backend,
        status=STATUS_PENDING,
        actor=actor,
        created_at=created_at,
    )
    db.add(anchor)
    try:
        db.flush()
    except IntegrityError:
        # 并发锚定同一个链头：唯一约束只放一条过去，另一条直接复用已有记录。
        db.rollback()
        existing = db.scalar(
            select(AuditAnchor).where(
                AuditAnchor.seq == latest.seq,
                AuditAnchor.entry_hash == latest.entry_hash,
            )
        )
        if existing is None:
            raise
        return existing

    if backend != "none":
        _publish(anchor)

    # 锚定本身也留审计痕迹。它会让链头前进一步，下一次锚定覆盖它。
    from app.services.audit.service import AuditService

    AuditService(db).record(
        action="audit.anchor",
        actor=actor,
        resource=f"audit_chain:{current_tenant()}",
        decision="allow",
        reason="锚定审计链头",
        detail={
            "seq": anchor.seq,
            "anchor_hash": anchor.anchor_hash,
            "backend": anchor.backend,
            "status": anchor.status,
        },
    )
    db.commit()
    db.refresh(anchor)
    return anchor


def flush_pending(db: Session, limit: int = 20) -> int:
    """补发之前发布失败的锚点。返回成功条数。"""
    rows = db.scalars(
        select(AuditAnchor)
        .where(AuditAnchor.status != STATUS_PUBLISHED, AuditAnchor.backend != "none")
        .order_by(AuditAnchor.created_at)
        .limit(max(1, limit))
    ).all()
    published = 0
    for row in rows:
        _publish(row)
        if row.status == STATUS_PUBLISHED:
            published += 1
    if rows:
        db.commit()
    return published


@dataclass(frozen=True)
class AnchorVerifyReport:
    chain: VerifyReport
    anchor_count: int = 0
    anchored_seq: int | None = None
    anchors_valid: bool = True
    anchor_broken_at: int | None = None
    anchor_reason: str | None = None
    pending: int = 0

    @property
    def valid(self) -> bool:
        return self.chain.valid and self.anchors_valid


def verify_with_anchors(db: Session) -> AnchorVerifyReport:
    """链校验 + 锚点校验。"""
    chain = verify_chain(db)
    anchors = db.scalars(select(AuditAnchor).order_by(AuditAnchor.seq, AuditAnchor.created_at)).all()
    if not anchors:
        return AnchorVerifyReport(chain=chain)

    pending = sum(1 for row in anchors if row.status != STATUS_PUBLISHED)
    prev_hash: str | None = None
    head_seq = (
        db.scalar(select(AuditLog.seq).where(AuditLog.seq.is_not(None)).order_by(AuditLog.seq.desc()).limit(1))
        or 0
    )

    for row in anchors:
        if (row.prev_anchor_hash or None) != (prev_hash or None):
            return AnchorVerifyReport(
                chain=chain,
                anchor_count=len(anchors),
                anchored_seq=anchors[-1].seq,
                anchors_valid=False,
                anchor_broken_at=row.seq,
                anchor_reason="锚点链断裂：prev_anchor_hash 与上一条不匹配",
                pending=pending,
            )
        expected = compute_anchor_hash(
            prev_anchor_hash=row.prev_anchor_hash,
            tenant_id=row.tenant_id,
            seq=row.seq,
            entry_hash=row.entry_hash,
            created_at=row.created_at,
            backend=row.backend,
        )
        if expected != row.anchor_hash:
            return AnchorVerifyReport(
                chain=chain,
                anchor_count=len(anchors),
                anchored_seq=anchors[-1].seq,
                anchors_valid=False,
                anchor_broken_at=row.seq,
                anchor_reason="锚点内容被修改：anchor_hash 不匹配",
                pending=pending,
            )
        target = db.scalar(select(AuditLog).where(AuditLog.seq == row.seq))
        if target is None or target.entry_hash != row.entry_hash:
            return AnchorVerifyReport(
                chain=chain,
                anchor_count=len(anchors),
                anchored_seq=anchors[-1].seq,
                anchors_valid=False,
                anchor_broken_at=row.seq,
                anchor_reason="锚定的审计记录不存在或已被改写",
                pending=pending,
            )
        prev_hash = row.anchor_hash

    if head_seq < anchors[-1].seq:
        return AnchorVerifyReport(
            chain=chain,
            anchor_count=len(anchors),
            anchored_seq=anchors[-1].seq,
            anchors_valid=False,
            anchor_broken_at=anchors[-1].seq,
            anchor_reason=(
                f"链头回退：当前最大 seq 为 {head_seq}，小于已锚定的 {anchors[-1].seq}（锚点之后的记录被删除）"
            ),
            pending=pending,
        )

    return AnchorVerifyReport(
        chain=chain,
        anchor_count=len(anchors),
        anchored_seq=anchors[-1].seq,
        anchors_valid=True,
        pending=pending,
    )


async def anchor_loop() -> None:
    """后台循环：定期锚定 + 补发失败锚点。"""
    import asyncio

    from app.db.session import SessionLocal

    interval = max(5.0, settings.audit_anchor_interval_seconds)
    while True:
        try:
            await asyncio.sleep(interval)
            async with leader_lease(
                "audit_anchor", ttl_seconds=max(30.0, interval * 3)
            ) as leader:
                if not leader:
                    continue
                with SessionLocal() as db:
                    if settings.audit_anchor_backend != "none":
                        anchor_once(db)
                        flush_pending(db, settings.audit_anchor_flush_limit)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("audit anchor tick failed")
