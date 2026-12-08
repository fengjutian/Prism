"""会话级 ABAC「批量过滤」与「逐行判定」必须等价，且不能退化成 N+1。

`conversation_read_filter` 会把这个租户的会话一次性读出来逐行判定，再把命中的 id
用 `IN` 回灌给列表查询。为了不做 N+1，它把「身份侧事实」（分级上限、组共享集合）
预先算好传给 `decide()`——这些值只取决于身份，与具体资源无关，逐行重算就是
2N 次多余查询。

两个断言分别锁住：

1. **语义**：过滤结果与逐行 `decide()` 完全一致（预计算不能悄悄改变判定）；
2. **复杂度**：查询条数不随会话数增长（把预计算改回逐行就会失败）。
"""

from __future__ import annotations

from sqlalchemy import event, select

from app.core.security import principal_for
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal, engine
from app.models.entities import AbacRule, Conversation
from app.services.governance import abac

TENANT = "default"


def _developer():
    return principal_for(
        key_id="key_batch_filter",
        name="batch-filter-dev",
        role="developer",
        auth_method="api_key",
        tenant_id=TENANT,
        user_id="user_batch_filter",
    )


def _add_conversations(db, levels: tuple[str, ...], start: int) -> list[Conversation]:
    rows = [
        Conversation(agent_id="agent-x", title=f"conv-{start + index}", sensitivity=level)
        for index, level in enumerate(levels)
    ]
    db.add_all(rows)
    db.commit()
    return rows


def _count_queries(db, principal) -> tuple[int, set[str]]:
    """跑一次批量过滤，返回 (SQL 条数, 可见 id 集合)。"""
    statements: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    try:
        conditions = abac.conversation_read_filter(db, principal, Conversation.id)
        visible = {row.id for row in db.scalars(select(Conversation).where(*conditions))}
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    return len(statements), visible


def test_read_filter_matches_per_row_decide(client) -> None:
    principal = _developer()
    token = set_tenant(TENANT)
    try:
        with SessionLocal() as db:
            # 规则只放行 L3：其余会话走「默认拒绝」，这样可见集合既不是全集也不是空集，
            # 预计算漏掉任何一项都会让断言失败。
            db.add(
                AbacRule(
                    name="l3-only-read",
                    effect="allow",
                    resource_type="conversation",
                    action="read",
                    subject_roles=["developer"],
                    match={"sensitivity": "L3"},
                    enabled=True,
                    priority=10,
                )
            )
            db.commit()
            rows = _add_conversations(db, ("L1", "L2", "L3"), start=0)
            expected = {row.id for row in rows if row.sensitivity == "L3"}

            _, visible = _count_queries(db, principal)
            assert visible == expected

            # 与逐行判定逐条对齐：批量路径不能比单行路径更宽松或更严格。
            rules = abac.load_rules(db, resource_type="conversation", action="read")
            per_row = {
                row.id
                for row in rows
                if abac.decide(
                    db,
                    principal,
                    action="read",
                    resource_type="conversation",
                    resource=row,
                    rules=rules,
                ).allowed
            }
            assert per_row == expected

            # 复杂度：会话数翻 10 倍，查询条数不变。逐行重算身份侧事实会让这里线性增长。
            few, _ = _count_queries(db, principal)
            _add_conversations(db, ("L1", "L2", "L3") * 9, start=10)
            many, many_visible = _count_queries(db, principal)
            assert many == few, f"会话数增长后查询数从 {few} 变成 {many}（疑似 N+1）"
            assert len(many_visible) >= len(expected)
    finally:
        reset_tenant(token)
