"""策略引擎单元测试：deny-by-default、优先级、作用域与通配。"""

from types import SimpleNamespace

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent, PolicyRule
from app.services.governance.policy import PolicyEngine


def _add_rule(db, **fields) -> PolicyRule:
    rule = PolicyRule(**fields)
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def test_deny_by_default_when_no_rule_matches(client):
    with SessionLocal() as db:
        decision = PolicyEngine(db).evaluate(agent_id=None, tool_name="echo")

    assert decision.allowed is False
    assert decision.effect is None
    assert "默认拒绝" in decision.reason


def test_allow_rule_grants_access(client, agent):
    with SessionLocal() as db:
        _add_rule(db, agent_id=agent["id"], tool_name="echo", effect="allow", priority=100)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is True
    assert decision.effect == "allow"


def test_deny_wins_over_allow_at_same_priority(client, agent):
    with SessionLocal() as db:
        _add_rule(db, agent_id=agent["id"], tool_name="echo", effect="allow", priority=100)
        _add_rule(db, agent_id=agent["id"], tool_name="echo", effect="deny", priority=100)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is False
    assert decision.effect == "deny"


def test_higher_priority_wins(client, agent):
    with SessionLocal() as db:
        _add_rule(db, agent_id=agent["id"], tool_name="echo", effect="deny", priority=100)
        _add_rule(db, agent_id=agent["id"], tool_name="echo", effect="allow", priority=200)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is True


def test_agent_scoped_rule_beats_global_rule(client, agent):
    with SessionLocal() as db:
        # 全局放行、特定 Agent 拒绝：同优先级下更具体的规则生效
        _add_rule(db, agent_id=None, tool_name="echo", effect="allow", priority=100)
        _add_rule(db, agent_id=agent["id"], tool_name="echo", effect="deny", priority=100)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is False


def test_global_rule_applies_to_any_agent(client, agent):
    with SessionLocal() as db:
        _add_rule(db, agent_id=None, tool_name="echo", effect="allow", priority=100)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is True


def test_wildcard_rule_matches_any_tool(client, agent):
    with SessionLocal() as db:
        _add_rule(db, agent_id=agent["id"], tool_name="*", effect="allow", priority=100)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="some_future_tool")

    assert decision.allowed is True


def test_disabled_rule_is_ignored(client, agent):
    with SessionLocal() as db:
        _add_rule(
            db,
            agent_id=agent["id"],
            tool_name="echo",
            effect="allow",
            priority=100,
            enabled=False,
        )
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is False


def test_rule_for_other_tool_does_not_apply(client, agent):
    with SessionLocal() as db:
        _add_rule(db, agent_id=agent["id"], tool_name="other", effect="allow", priority=100)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is False


def test_rule_for_other_agent_does_not_apply(client, agent):
    with SessionLocal() as db:
        _add_rule(db, agent_id="another-agent", tool_name="echo", effect="allow", priority=100)
        decision = PolicyEngine(db).evaluate(agent_id=agent["id"], tool_name="echo")

    assert decision.allowed is False


def test_visio_flow_inherits_create_policy(client, agent, tmp_path, monkeypatch):
    config = tmp_path / "local-directory.txt"
    config.write_text(str(tmp_path), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    assert (
        client.patch(f"/api/v1/agents/{agent['id']}", json={"local_directory_access": "edit"}).status_code == 200
    )
    with SessionLocal() as db:
        _add_rule(db, agent_id=agent["id"], tool_name="visio.create", effect="allow", priority=100)
        engine = PolicyEngine(db)
        for name, read_only in (
            ("visio.create_flow", False),
            ("visio.create_native_flow", False),
            ("visio.create_native_flow_pages", False),
            ("visio.flow_patch", False),
            ("visio.import_json", False),
            ("visio.import_csv", False),
            ("visio.import_mermaid", False),
            ("visio.import_bpmn", False),
            ("visio.node_delete", False),
            ("visio.edge_delete", False),
            ("visio.node_rename", False),
            ("visio.node_style", False),
            ("visio.edge_style", False),
            ("visio.node_move", False),
            ("visio.auto_layout", False),
            ("visio.align", False),
            ("visio.distribute", False),
            ("visio.connector_route", False),
            ("visio.connector_waypoints", False),
            ("visio.connector_glue", False),
            ("visio.page_fit", False),
            ("visio.apply_theme", False),
            ("visio.set_page", False),
            ("visio.add_legend", False),
            ("visio.add_title", False),
            ("visio.lane_add", False),
            ("visio.lane_remove", False),
            ("visio.lane_rename", False),
            ("visio.lane_reorder", False),
            ("visio.page_add", False),
            ("visio.page_delete", False),
            ("visio.page_rename", False),
            ("visio.page_reorder", False),
            ("visio.page_duplicate", False),
            ("visio.export_pdf", False),
            ("visio.export_png", False),
            ("visio.export_svg", False),
            ("visio.export_json", False),
            ("visio.export_mermaid", False),
            ("visio.render", False),
            ("visio.flow_read", True),
            ("visio.flow_validate", True),
            ("visio.check_overlap", True),
            ("visio.check_flow", True),
            ("visio.inspect", True),
            ("visio.shape_data_get", True),
            ("visio.shape_data_set", False),
            ("visio.set_alt_text", False),
            ("visio.add_comment", False),
            ("visio.add_link", False),
            ("visio.check_contrast", True),
            ("visio.check_reading_order", True),
            ("visio.audit", True),
            ("visio.add_page_link", False),
            ("visio.layer_list", True),
            ("visio.layer_add", False),
            ("visio.layer_assign", False),
            ("visio.layer_delete", False),
            ("visio.stencil_list", True),
            ("visio.master_list", True),
            ("visio.master_use", False),
            ("visio.template_list", True),
            ("visio.template_use", False),
            ("visio.check_lanes", True),
            ("visio.check_links", True),
            ("visio.flow_diff", True),
            ("visio.flow_extract", False),
            ("visio.flow_extract_subflow", False),
            ("visio.flow_merge", False),
        ):
            tool = SimpleNamespace(name=name, execution_type="builtin", read_only=read_only)
            assert engine.evaluate_tool(agent_id=agent["id"], tool=tool).allowed


def test_directory_isolation_denials_are_distinct_and_actionable(client, agent):
    with SessionLocal() as db:
        current = db.get(Agent, agent["id"])
        current.directory_guard_enabled = True
        db.commit()
        engine = PolicyEngine(db)

        local = SimpleNamespace(name="local_directory.read", execution_type="builtin", read_only=True)
        no_grant = engine.evaluate_tool(agent_id=agent["id"], tool=local)
        assert not no_grant.allowed
        assert "未授权本地目录" in no_grant.reason
        assert "授予" in no_grant.reason

        shell = SimpleNamespace(name="shell.exec", execution_type="executor", config={"runtime": "shell"})
        not_isolated = engine.evaluate_tool(agent_id=agent["id"], tool=shell)
        assert not not_isolated.allowed
        assert "未接入目录隔离" in not_isolated.reason
        assert "执行器" in not_isolated.reason
