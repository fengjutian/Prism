"""把旧 ``memories`` 表迁移进独立记忆库。

用法（在 ``backend/`` 目录下）：

    python -m scripts.migrate_memories --dry-run   # 只统计，不写
    python -m scripts.migrate_memories --apply     # 写入记忆库 + 标注表
    python -m scripts.migrate_memories --apply --drop-old   # 成功后删掉旧表

设计：
* 幂等靠「标注表非空就拒绝」，避免重复导入把同一条记忆写成两遍；
* ``--drop-old`` 只在全部租户迁移成功后才执行；
* 旧表的 ``id`` 不保留——原子 id 由记忆库生成，标注表用新 id 记录归属。
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.entities import Memory, MemoryAnnotation
from app.services.memory_store.library import LibraryStore


def _migrate_tenant(db: Session, tenant_id: str, *, dry_run: bool) -> tuple[int, int]:
    rows = db.scalars(
        select_memories().where(Memory.tenant_id == tenant_id).order_by(Memory.created_at, Memory.id)
    ).all()
    if dry_run:
        return len(rows), 0
    store = LibraryStore(db, tenant_id)
    created = 0
    for row in rows:
        store.save(
            row.content,
            agent_id=row.agent_id,
            tags=list(row.tags or []),
            level=row.sensitivity,
            source_conversation_id=row.source_conversation_id,
        )
        created += 1
    db.commit()
    return len(rows), created


def select_memories():
    from sqlalchemy import select

    return select(Memory)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="真正写入（默认 dry-run）")
    parser.add_argument("--drop-old", action="store_true", help="迁移成功后删除旧 memories 表")
    parser.add_argument("--force", action="store_true", help="标注表非空时仍然执行")
    args = parser.parse_args()

    with SessionLocal() as db:
        existing = db.scalar(text("SELECT COUNT(*) FROM memory_annotations"))
        if existing and not args.force:
            print(f"memory_annotations 已有 {existing} 行；确认要重复导入请加 --force")
            return 2

        tenants = list(db.scalars(text("SELECT DISTINCT tenant_id FROM memories")).all())
        total = created = 0
        for tenant_id in tenants:
            count, written = _migrate_tenant(db, tenant_id, dry_run=not args.apply)
            total += count
            created += written
            print(f"tenant={tenant_id}: 读到 {count} 条，写入 {written} 条")

        print(f"合计：读到 {total} 条，写入 {created} 条")
        if args.apply and args.drop_old:
            db.execute(text("DROP TABLE memories"))
            db.commit()
            print("已删除旧表 memories")
        elif not args.apply:
            print("dry-run：未写入。确认后加 --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
