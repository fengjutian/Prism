"""把旧 ``memories`` 表迁移进独立记忆库。

用法（在 ``backend/`` 目录下）：

    python -m scripts.migrate_memories                     # dry-run：只统计，不写
    python -m scripts.migrate_memories --dry-run           # 同上（写出来只为让命令自解释）
    python -m scripts.migrate_memories --apply             # 写入记忆库 + 标注表
    python -m scripts.migrate_memories --apply --drop-old  # 成功后删掉旧表
    python -m scripts.migrate_memories --apply --force     # 不判重，强制写入（会写出重复记忆）

设计：
* **可重跑**：按「正文 + 标签」判重，规则与 portable 导入一致。
  已经迁过的旧记忆直接跳过；上次迁移崩在半路留下的孤儿 atom
  （记忆库里有、主库没标注）就地补标注，不会写第二遍。
* **不误伤**：旧表与标注表是两回事。标注表里已有的其它记忆（正常 API 写入的）
  不会阻塞迁移，只有正文重复才算重复。
* **不吞错**：单条记忆被治理规则拦下时跳过并记账，最后**保留旧表**，
  避免「迁移了一半、旧表也没了」的数据丢失；修掉后重跑即可。
* ``--drop-old`` 只在全部租户迁移成功后才执行；
* 旧表的 ``id`` 不保留——原子 id 由记忆库生成，标注表用新 id 记录归属；
  旧记忆的 ``created_at`` 写进标注表，不丢原始时间。
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Memory, MemoryAnnotation
from app.services.memory_store.library import LibraryStore, open_memory

# 单个命名空间一次扫多少 atom：判重要同时覆盖「已经迁过的」和「孤儿」两类。
_ATOM_SCAN_LIMIT = 100_000


def _key(content: str, tags: list[str]) -> tuple[str, tuple[str, ...]]:
    """判重键：正文 + 标签（与 portable 导入同一套规则）。"""
    return (content.strip(), tuple(tags or []))


def _scope_state(
    db: Session, tenant_id: str, scope_agent_id: str | None
) -> tuple[dict[tuple[str, tuple[str, ...]], str], dict[str, list[str]]]:
    """列出该命名空间下的 atom，区分「有标注」与「孤儿」。

    返回 ``(annotated, orphan)``：
    * ``annotated``：``{判重键: atom_id}``，已经迁过来的记忆；
    * ``orphan``：``{正文: [atom_id, ...]}``，记忆库里有、主库没标注的半成品。

    孤儿按正文归堆而不是一对一：旧表里可能有**多条正文相同、标签不同**的记忆，
    它们对应同样多个孤儿，写成一对一会认领不全、把同一条记忆写出第二份。
    """
    with open_memory(tenant_id, scope_agent_id) as memory:
        atoms = memory.list_atoms(limit=_ATOM_SCAN_LIMIT)
    if not atoms:
        return {}, {}
    atom_ids = [atom.id for atom in atoms]
    annotations = {
        row.id: row for row in db.scalars(select(MemoryAnnotation).where(MemoryAnnotation.id.in_(atom_ids))).all()
    }
    annotated: dict[tuple[str, tuple[str, ...]], str] = {}
    orphan: dict[str, list[str]] = {}
    for atom in atoms:
        content = (atom.assertion or "").strip()
        annotation = annotations.get(atom.id)
        if annotation is None:
            orphan.setdefault(content, []).append(atom.id)
            continue
        annotated.setdefault(_key(content, list(annotation.tags or [])), atom.id)
    return annotated, orphan


def _migrate_tenant(
    db: Session, tenant_id: str, *, dry_run: bool, force: bool
) -> tuple[dict[str, int], list[str]]:
    """迁移一个租户的旧记忆。

    返回 ``(计数, 失败明细)``。计数含读到的条数与写入/跳过/回收/失败的条数。
    """
    rows = db.scalars(
        select(Memory).where(Memory.tenant_id == tenant_id).order_by(Memory.created_at, Memory.id)
    ).all()
    counters = {"read": len(rows), "created": 0, "skipped": 0, "recovered": 0, "failed": 0}
    if dry_run or not rows:
        return counters, []

    store = LibraryStore(db, tenant_id)
    by_scope: dict[str | None, list[Memory]] = {}
    for row in rows:
        by_scope.setdefault(row.agent_id, []).append(row)

    failures: list[str] = []
    for scope_agent_id, scope_rows in by_scope.items():
        annotated: dict[tuple[str, tuple[str, ...]], str] = {}
        orphan: dict[str, list[str]] = {}
        if not force:
            annotated, orphan = _scope_state(db, tenant_id, scope_agent_id)
        for row in scope_rows:
            content = (row.content or "").strip()
            if not content:
                # 空白正文迁过去只会变成一条空记忆，跟 portable 导入一个口径：跳过。
                counters["skipped"] += 1
                continue
            tags = list(row.tags or [])
            key = _key(content, tags)
            if not force:
                if key in annotated:
                    counters["skipped"] += 1
                    continue
                orphan_ids = orphan.get(content) or []
                orphan_id = orphan_ids.pop(0) if orphan_ids else None
                if orphan_id is not None:
                    # 上次崩在半路：atom 已经在记忆库里，只差宿主标注，补上即可。
                    store.adopt(
                        orphan_id,
                        agent_id=row.agent_id,
                        tags=tags,
                        level=row.sensitivity,
                        source_conversation_id=row.source_conversation_id,
                        created_at=row.created_at,
                    )
                    annotated[key] = orphan_id
                    counters["recovered"] += 1
                    continue
            try:
                item = store.save(
                    content,
                    agent_id=row.agent_id,
                    tags=tags,
                    level=row.sensitivity,
                    source_conversation_id=row.source_conversation_id,
                    created_at=row.created_at,
                )
            except AppError as exc:
                # 治理规则拦下了这条（密级越权 / 命中脱敏策略）：记账跳过，不拖垮整批。
                counters["failed"] += 1
                failures.append(f"{row.id}: {exc.message}")
                continue
            annotated[key] = item.id
            counters["created"] += 1
    db.commit()
    return counters, failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="真正写入（默认 dry-run）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写（默认行为）")
    parser.add_argument("--drop-old", action="store_true", help="迁移成功后删除旧 memories 表")
    parser.add_argument("--force", action="store_true", help="不判重，强制写入（会写出重复记忆）")
    args = parser.parse_args()

    with SessionLocal() as db:
        tenants = list(db.scalars(text("SELECT DISTINCT tenant_id FROM memories")).all())
        if not tenants:
            print("旧 memories 表为空，无需迁移")
            return 0

        total = {"read": 0, "created": 0, "skipped": 0, "recovered": 0, "failed": 0}
        failures: list[str] = []
        for tenant_id in tenants:
            counters, tenant_failures = _migrate_tenant(db, tenant_id, dry_run=not args.apply, force=args.force)
            for name in total:
                total[name] += counters[name]
            failures.extend(tenant_failures)
            print(
                f"tenant={tenant_id}: 读到 {counters['read']} 条，写入 {counters['created']} 条，"
                f"跳过 {counters['skipped']} 条，回收 {counters['recovered']} 条，"
                f"失败 {counters['failed']} 条"
            )
        print(
            f"合计：读到 {total['read']} 条，写入 {total['created']} 条，"
            f"跳过 {total['skipped']} 条，回收 {total['recovered']} 条，失败 {total['failed']} 条"
        )
        if failures:
            print("以下记忆没有迁过去（旧表会保留）：")
            for line in failures:
                print(f"  {line}")
        if not args.apply:
            print("dry-run：未写入。确认后加 --apply")
            return 0
        if total["failed"]:
            print("有记忆迁移失败，保留旧表；处理完重跑即可（已迁过的会自动跳过）")
            return 1
        if args.drop_old:
            db.execute(text("DROP TABLE memories"))
            db.commit()
            print("已删除旧表 memories")
    return 0


if __name__ == "__main__":
    sys.exit(main())
