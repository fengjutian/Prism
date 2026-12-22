"""存量文档批量打标（V0.5 P1 / FR-9 的配套脚本）。

用法（在 ``backend/`` 下）：

    # 先看会改什么，不落库
    python -m scripts.tag_sensitivity --tenant default \
        --rule "合同*=L3" --rule "财务*=L4" --dry-run

    # 确认后执行
    python -m scripts.tag_sensitivity --tenant default \
        --rule "合同*=L3" --rule "财务*=L4"

规则语法是 ``通配符=级别``，匹配对象是 ``知识库名/目录/文档名``（不区分大小写，
``*`` 与 ``?`` 按 fnmatch 语义）。多个规则命中时取**较严**者。

## 三条安全约束

1. **默认只升不降**：目标级别低于当前级别时跳过，除非显式 ``--allow-downgrade``。
   批量脚本最大的风险不是漏标，而是一次手滑把机密全降成公开。
2. **默认不碰系统库**：产物索引用的系统知识库不在用户视野里，不该被批量脚本改。
3. **每批提交并写审计**：走的是与接口同一个 `sensitivity.record_change`，
   「谁在什么时候把哪份文档改成了什么级别」在审计里能查到。
"""

from __future__ import annotations

import argparse
import fnmatch
import sys
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.tenancy import set_tenant, tenant_id_var
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.services.governance import sensitivity

_load_session = partial(import_module, "app.db.session")



@dataclass(frozen=True)
class Rule:
    pattern: str
    level: str


@dataclass
class Summary:
    scanned: int = 0
    changed: int = 0
    skipped_downgrade: int = 0
    unchanged: int = 0
    samples: list[str] = field(default_factory=list)


def parse_rule(text: str) -> Rule:
    """解析 ``通配符=级别``。级别非法会立刻失败——批量脚本不该带着坏规则跑。"""
    if "=" not in text:
        raise ValueError(f"规则 {text!r} 缺少 '='（形如 合同*=L3）")
    pattern, _, raw_level = text.rpartition("=")
    pattern = pattern.strip()
    if not pattern:
        raise ValueError("规则的通配符不能为空")
    return Rule(pattern=pattern, level=sensitivity.normalize(raw_level.strip()))


def match_rule(rule: Rule, haystack: str) -> bool:
    return fnmatch.fnmatchcase(haystack.casefold(), rule.pattern.casefold())


def target_level(
    *, knowledge_base: str, folder_path: str, name: str, rules: list[Rule], default: str | None
) -> str | None:
    """算出这份文档应有的级别；没有规则命中且没有默认值时返回 None（跳过）。"""
    haystack = f"{knowledge_base}/{folder_path}/{name}".replace("//", "/")
    matched = [rule.level for rule in rules if match_rule(rule, haystack)]
    if matched:
        return sensitivity.max_level(*matched)
    return default


def apply_rules(
    db: Session,
    *,
    rules: list[Rule],
    default: str | None = None,
    knowledge_base_ids: list[str] | None = None,
    dry_run: bool = False,
    allow_downgrade: bool = False,
) -> Summary:
    """在当前租户上下文里执行批量打标。调用方负责设置租户并提交。"""
    summary = Summary()
    statement = select(KnowledgeDocument).where(
        KnowledgeDocument.knowledge_base_id.in_(select(KnowledgeBase.id).where(KnowledgeBase.is_system.is_(False)))
    )
    if knowledge_base_ids:
        statement = statement.where(KnowledgeDocument.knowledge_base_id.in_(knowledge_base_ids))
    statement = statement.order_by(KnowledgeDocument.created_at, KnowledgeDocument.id)

    names = {
        base.id: base.name
        for base in db.scalars(select(KnowledgeBase).where(KnowledgeBase.is_system.is_(False))).all()
    }

    for document in db.scalars(statement).all():
        summary.scanned += 1
        target = target_level(
            knowledge_base=names.get(document.knowledge_base_id, ""),
            folder_path=document.folder_path or "",
            name=document.name,
            rules=rules,
            default=default,
        )
        if target is None or target == document.sensitivity:
            summary.unchanged += 1
            continue
        if sensitivity.rank(target) < sensitivity.rank(document.sensitivity) and not allow_downgrade:
            summary.skipped_downgrade += 1
            continue

        if not dry_run:
            sensitivity.record_change(
                db,
                resource_type="knowledge_document",
                resource_id=document.id,
                old=document.sensitivity,
                new=target,
            )
            document.sensitivity = target
            document.sensitivity_source = "policy"

        summary.changed += 1
        if len(summary.samples) < 20:
            summary.samples.append(
                f"{document.name}: {document.sensitivity} → {target}"
                if dry_run
                else f"{document.name}: → {target}"
            )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, help="租户 id")
    parser.add_argument(
        "--rule",
        action="append",
        default=[],
        metavar="PATTERN=LEVEL",
        help="例如 '合同*=L3'；可重复，多个命中取较严者",
    )
    parser.add_argument("--default", help="没有规则命中时使用的级别（不传则跳过）")
    parser.add_argument("--kb", action="append", default=[], help="只处理这些知识库 id")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不落库")
    parser.add_argument(
        "--allow-downgrade",
        action="store_true",
        help="允许把已有级别调低（默认跳过，防止批量误降）",
    )
    args = parser.parse_args()

    try:
        rules = [parse_rule(item) for item in args.rule]
        default = sensitivity.normalize(args.default) if args.default else None
    except (ValueError, AppError) as exc:
        print(f"规则无效：{exc}", file=sys.stderr)
        return 2
    if not rules and default is None:
        print("至少给一个 --rule 或 --default，否则没有任何可做的事", file=sys.stderr)
        return 2

    SessionLocal = _load_session().SessionLocal

    token = set_tenant(args.tenant)
    try:
        with SessionLocal() as db:
            summary = apply_rules(
                db,
                rules=rules,
                default=default,
                knowledge_base_ids=args.kb or None,
                dry_run=args.dry_run,
                allow_downgrade=args.allow_downgrade,
            )
            if not args.dry_run:
                db.commit()
    finally:
        tenant_id_var.reset(token)

    print(
        f"租户 {args.tenant}：扫描 {summary.scanned}，"
        f"{'将改' if args.dry_run else '已改'} {summary.changed}，"
        f"跳过降级 {summary.skipped_downgrade}，未变 {summary.unchanged}"
    )
    for line in summary.samples:
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
