"""存量文档批量打标脚本（FR-9 配套）：只升不降、默认不碰系统库、留审计。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import AuditLog, KnowledgeDocument
from scripts.tag_sensitivity import Rule, apply_rules, parse_rule, target_level


def _create(client, name: str, level: str = "L1", docs: tuple[str, ...] = ()) -> dict:
    base = client.post(
        "/api/v1/knowledge-bases", json={"name": name, "sensitivity": level}
    ).json()
    for doc in docs:
        response = client.post(
            f"/api/v1/knowledge-bases/{base['id']}/documents",
            json={"name": doc, "content": f"{doc}的正文"},
        )
        assert response.status_code == 201, response.text
    return base


def test_target_level_takes_strictest_match():
    rules = [Rule("财务库/*合同*", "L3"), Rule("财务库/*", "L4")]
    level = target_level(
        knowledge_base="财务库", folder_path="", name="合同A", rules=rules, default=None
    )
    assert level == "L4"


def test_target_level_returns_default_when_no_match():
    assert target_level(
        knowledge_base="库", folder_path="", name="x", rules=[Rule("合同*", "L3")], default="L2"
    ) == "L2"
    assert target_level(
        knowledge_base="库", folder_path="", name="x", rules=[Rule("合同*", "L3")], default=None
    ) is None


def test_parse_rule_rejects_invalid():
    with pytest.raises(ValueError):
        parse_rule("no-level")
    with pytest.raises(AppError):
        parse_rule("合同*=L9")


def test_apply_rules_upgrades_and_audits(client):
    _create(client, "财务库", docs=("合同A", "其他文档"))
    with SessionLocal() as db:
        summary = apply_rules(db, rules=[Rule("财务库/*合同*", "L3")])
        db.commit()
    assert summary.scanned == 2
    assert summary.changed == 1

    with SessionLocal() as db:
        docs = {row.name: row for row in db.scalars(select(KnowledgeDocument)).all()}
        assert docs["合同A"].sensitivity == "L3"
        assert docs["合同A"].sensitivity_source == "policy"
        assert docs["其他文档"].sensitivity == "L1"
        entry = db.scalar(select(AuditLog).where(AuditLog.action == "sensitivity.set"))
    assert entry is not None
    assert entry.resource.startswith("knowledge_document:")


def test_apply_rules_skips_downgrade_by_default(client):
    _create(client, "机密库", level="L3", docs=("方案",))
    with SessionLocal() as db:
        summary = apply_rules(db, rules=[Rule("*", "L1")])
        db.commit()
    assert summary.changed == 0
    assert summary.skipped_downgrade == 1

    with SessionLocal() as db:
        assert db.scalar(select(KnowledgeDocument)).sensitivity == "L3"


def test_apply_rules_allows_downgrade_when_explicit(client):
    _create(client, "机密库", level="L3", docs=("方案",))
    with SessionLocal() as db:
        summary = apply_rules(db, rules=[Rule("*", "L1")], allow_downgrade=True)
        db.commit()
    assert summary.changed == 1
    with SessionLocal() as db:
        assert db.scalar(select(KnowledgeDocument)).sensitivity == "L1"
        entry = db.scalar(select(AuditLog).where(AuditLog.action == "sensitivity.downgrade"))
    assert entry is not None


def test_dry_run_does_not_write(client):
    _create(client, "财务库", docs=("合同A",))
    with SessionLocal() as db:
        summary = apply_rules(db, rules=[Rule("*合同*", "L3")], dry_run=True)
        db.commit()
    assert summary.changed == 1  # 报告上算“将改”
    with SessionLocal() as db:
        assert db.scalar(select(KnowledgeDocument)).sensitivity == "L1"


def test_system_knowledge_base_is_skipped(client):
    """产物索引用的系统库不该被批量脚本改。"""
    from app.services.artifacts.index import ensure_system_base

    _create(client, "用户库", docs=("合同A",))
    with SessionLocal() as db:
        ensure_system_base(db)
        db.commit()

    with SessionLocal() as db:
        summary = apply_rules(db, rules=[Rule("*", "L4")])
        db.commit()
    # 只有用户库那一篇会被扫到
    assert summary.scanned == 1
