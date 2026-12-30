"""迁移脚本：旧 ``memories`` 表 → 独立记忆库。

盯三件容易出错的事：
* 旧表和标注表是两回事——标注表里已有的其它记忆不能阻塞迁移；
* 重跑不写重复（按「正文 + 标签」判重，规则与 portable 导入一致）；
* 中途崩溃留下的孤儿 atom 会被回收，既不写重复也不丢记忆。
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect

from app.core.errors import AppError, ErrorCode
from app.db.session import Base, SessionLocal, engine
from app.models.entities import Memory, MemoryAnnotation
from app.services.memory_store.library import LibraryStore, open_memory
from scripts import migrate_memories


def _seed_legacy(agent_id: str) -> None:
    """造几条旧表数据：正文 + 标签 + 密级 + 来源会话，覆盖真实形状。"""
    with SessionLocal() as db:
        db.add(
            Memory(
                id="legacy-1",
                agent_id=agent_id,
                content="第一条旧记忆",
                tags=["甲", "乙"],
                tenant_id="default",
            )
        )
        db.add(
            Memory(
                id="legacy-2",
                agent_id=agent_id,
                content="第二条旧记忆",
                tags=["丙"],
                sensitivity="L2",
                tenant_id="default",
            )
        )
        db.add(
            Memory(
                id="legacy-3",
                agent_id=None,
                content="租户级旧记忆",
                tags=[],
                tenant_id="default",
            )
        )
        db.commit()


def _run(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["migrate_memories", *args])
    return migrate_memories.main()


def _atoms(scope_agent_id: str | None) -> list:
    with open_memory("default", scope_agent_id) as memory:
        return memory.list_atoms(limit=1000)


def _annotation_count() -> int:
    with SessionLocal() as db:
        return db.query(MemoryAnnotation).count()


def test_migration_moves_every_legacy_memory(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    _seed_legacy(agent["id"])

    assert _run(monkeypatch, "--apply") == 0

    assert _annotation_count() == 3
    assert len(_atoms(agent["id"])) == 2
    assert len(_atoms(None)) == 1


def test_rerun_does_not_write_duplicates(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    _seed_legacy(agent["id"])

    assert _run(monkeypatch, "--apply") == 0
    first_atoms = len(_atoms(agent["id"])) + len(_atoms(None))
    first_annotations = _annotation_count()

    # 再跑一遍：应当全部跳过，库里不多一条 atom，也不多一条标注。
    assert _run(monkeypatch, "--apply") == 0

    assert len(_atoms(agent["id"])) + len(_atoms(None)) == first_atoms
    assert _annotation_count() == first_annotations


def test_existing_annotations_do_not_block_migration(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    """标注表里已有的其它记忆（正常 API 写入的）与旧表无关，不能阻塞迁移。"""
    with SessionLocal() as db:
        db.add(
            MemoryAnnotation(
                id="unrelated-annotation",
                tenant_id="default",
                agent_id=agent["id"],
                tags=["无关"],
            )
        )
        db.commit()
    _seed_legacy(agent["id"])

    assert _run(monkeypatch, "--apply") == 0

    assert _annotation_count() == 4  # 1 条无关的 + 3 条迁过来的


def test_interrupted_run_is_recovered_without_duplicates(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    """崩在「atom 已写进记忆库、主库事务没提交」的半路，重跑要能接上。"""
    _seed_legacy(agent["id"])
    original_save = LibraryStore.save
    calls = {"n": 0}

    def flaky_save(self, content, **kwargs):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("模拟进程被杀掉")
        return original_save(self, content, **kwargs)

    # 用 context() 把补丁限制在这个作用域里：monkeypatch.undo() 会把 conftest 里
    # memory_dir 的隔离补丁一起撤销，记忆库就跑到默认目录去了。
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LibraryStore, "save", flaky_save)
        with pytest.raises(RuntimeError):
            _run(monkeypatch, "--apply")
    # 崩溃后：记忆库里有 1 个 atom，主库里一条标注都没有（事务回滚了）。
    assert len(_atoms(agent["id"])) == 1
    assert _annotation_count() == 0

    # 重跑：孤儿的 atom 被回收，不写第二份；剩下的正常迁过去。
    assert _run(monkeypatch, "--apply") == 0

    assert len(_atoms(agent["id"])) == 2
    assert len(_atoms(None)) == 1
    assert _annotation_count() == 3


def test_interrupted_run_recovers_duplicate_contents(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    """旧表里有多条**正文相同、标签不同**的记忆时，孤儿也要认领得完。"""
    with SessionLocal() as db:
        for index, tag in enumerate(["甲", "乙", "丙"]):
            db.add(
                Memory(
                    id=f"legacy-same-{index}",
                    agent_id=agent["id"],
                    content="同一条正文",
                    tags=[tag],
                    tenant_id="default",
                )
            )
        db.commit()

    original_save = LibraryStore.save
    calls = {"n": 0}

    def flaky_save(self, content, **kwargs):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] > 2:
            raise RuntimeError("模拟进程被杀掉")
        return original_save(self, content, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LibraryStore, "save", flaky_save)
        with pytest.raises(RuntimeError):
            _run(monkeypatch, "--apply")

    assert len(_atoms(agent["id"])) == 2  # 崩溃留下 2 个孤儿

    assert _run(monkeypatch, "--apply") == 0

    # 三条旧记忆对应三个 atom：两个孤儿被回收，一个新写。不多不少。
    assert len(_atoms(agent["id"])) == 3
    assert _annotation_count() == 3


def test_blank_content_is_skipped(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    with SessionLocal() as db:
        db.add(
            Memory(
                id="legacy-blank",
                agent_id=agent["id"],
                content="   ",
                tags=["空"],
                tenant_id="default",
            )
        )
        db.commit()

    assert _run(monkeypatch, "--apply") == 0

    assert _atoms(agent["id"]) == []
    assert _annotation_count() == 0


def test_created_at_is_preserved(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    stamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    with SessionLocal() as db:
        db.add(
            Memory(
                id="legacy-stamp",
                agent_id=agent["id"],
                content="带时间戳的旧记忆",
                tags=["时间"],
                tenant_id="default",
                created_at=stamp,
            )
        )
        db.commit()

    assert _run(monkeypatch, "--apply") == 0

    with SessionLocal() as db:
        annotation = db.query(MemoryAnnotation).one()
        assert annotation.created_at is not None
        assert annotation.created_at.year == 2026
        assert annotation.created_at.month == 1
        assert annotation.created_at.day == 2


def test_blocked_memory_keeps_old_table(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    """一条记忆被治理规则拦下时：跳过并记账，旧表保留，不做「迁一半还删表」。"""
    _seed_legacy(agent["id"])
    original_save = LibraryStore.save

    def blocked_save(self, content, **kwargs):  # type: ignore[no-untyped-def]
        if content == "第二条旧记忆":
            raise AppError(ErrorCode.GUARDRAIL_BLOCKED, "长期记忆未通过内容审核")
        return original_save(self, content, **kwargs)

    monkeypatch.setattr(LibraryStore, "save", blocked_save)

    assert _run(monkeypatch, "--apply", "--drop-old") == 1

    with SessionLocal() as db:
        assert db.query(Memory).count() == 3  # 旧表还在
        assert db.query(MemoryAnnotation).count() == 2


def test_drop_old_removes_legacy_table(monkeypatch: pytest.MonkeyPatch, agent: dict) -> None:
    _seed_legacy(agent["id"])

    assert _run(monkeypatch, "--apply", "--drop-old") == 0

    assert not inspect(engine).has_table("memories")
    assert _annotation_count() == 3

    # 测试库是整个 session 共享的，旧表被删掉后 clean_tables 夹具和后面的用例
    # 都会因为「no such table: memories」炸掉，所以这里把表原样建回来。
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["memories"]], checkfirst=True)
