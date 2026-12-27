from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import AuditLog, EgressCommandRule
from app.services.execution.executor_client import network_policy


def _allowlist_settings(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com,github.com")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    monkeypatch.setattr(settings, "executor_egress_tool_allowlists", "")
    monkeypatch.setattr(settings, "executor_egress_command_allowlists", "")
    monkeypatch.setattr(settings, "executor_egress_rules_dir", str(tmp_path / "rules"))
    monkeypatch.setattr(settings, "executor_egress_token", "secret")
    monkeypatch.setattr(settings, "executor_egress_dynamic_rules_enabled", True)


def test_dynamic_command_rules_narrow_and_static_wins(monkeypatch, tmp_path, client):
    _allowlist_settings(monkeypatch, tmp_path)
    tool = f"run_shell_dynamic_{uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(
            EgressCommandRule(
                tool_name=tool,
                command_prefix="git ",
                allowlist="github.com",
                enabled=True,
            )
        )
        db.add(
            EgressCommandRule(
                tool_name=tool,
                command_prefix="git push ",
                allowlist="api.example.com",
                enabled=True,
            )
        )
        db.commit()

    assert network_policy(tool, "git push origin")["allowlist"] == ["api.example.com"]
    assert network_policy(tool, "git clone repo")["allowlist"] == ["github.com"]
    assert network_policy(tool, "echo hi")["allowlist"] == [
        "api.example.com",
        "github.com",
    ]

    monkeypatch.setattr(
        settings,
        "executor_egress_command_allowlists",
        json.dumps({tool: [{"prefix": "git ", "allowlist": "api.example.com"}]}),
    )
    assert network_policy(tool, "git push origin")["allowlist"] == ["api.example.com"]


def test_dynamic_command_rules_require_rules_dir_and_token(monkeypatch, tmp_path, client):
    _allowlist_settings(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "executor_egress_rules_dir", "")
    with pytest.raises(AppError) as exc:
        network_policy("run_shell", "git status")
    assert "EXECUTOR_EGRESS_DYNAMIC_RULES_ENABLED" in exc.value.message


def test_dynamic_rule_api_rejects_disabled_or_static_tools(client, monkeypatch):
    tool = f"run_shell_conflict_{uuid4().hex[:8]}"
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com")
    monkeypatch.setattr(settings, "executor_egress_tool_allowlists", "")
    monkeypatch.setattr(settings, "executor_egress_command_allowlists", "")
    monkeypatch.setattr(settings, "executor_egress_dynamic_rules_enabled", False)
    disabled = client.post(
        "/api/v1/egress-command-rules",
        json={"tool_name": tool, "command_prefix": "git ", "allowlist": ["api.example.com"]},
    )
    assert disabled.status_code == 409

    monkeypatch.setattr(settings, "executor_egress_dynamic_rules_enabled", True)
    monkeypatch.setattr(
        settings,
        "executor_egress_command_allowlists",
        json.dumps({tool: [{"prefix": "git ", "allowlist": "api.example.com"}]}),
    )
    conflict = client.post(
        "/api/v1/egress-command-rules",
        json={"tool_name": tool, "command_prefix": "git ", "allowlist": ["api.example.com"]},
    )
    assert conflict.status_code == 409


def test_dynamic_rule_api_requires_policy_permission(client, monkeypatch, make_key):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com")
    monkeypatch.setattr(settings, "executor_egress_tool_allowlists", "")
    monkeypatch.setattr(settings, "executor_egress_command_allowlists", "")
    monkeypatch.setattr(settings, "executor_egress_dynamic_rules_enabled", True)
    response = client.post(
        "/api/v1/egress-command-rules",
        json={
            "tool_name": "run_shell",
            "command_prefix": "git ",
            "allowlist": ["api.example.com"],
        },
        headers={"Authorization": f"Bearer {make_key('developer')}"},
    )
    assert response.status_code == 403


def test_dynamic_rule_api_crud_and_audit(client, monkeypatch):
    monkeypatch.setattr(settings, "executor_egress_dynamic_rules_enabled", True)
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com,github.com")
    monkeypatch.setattr(settings, "executor_egress_tool_allowlists", "")
    monkeypatch.setattr(settings, "executor_egress_command_allowlists", "")
    tool = f"run_shell_api_{uuid4().hex[:8]}"

    response = client.post(
        "/api/v1/egress-command-rules",
        json={
            "tool_name": tool,
            "command_prefix": "git ",
            "allowlist": ["GITHUB.COM"],
            "enabled": True,
        },
    )
    assert response.status_code == 201, response.text
    rule = response.json()
    assert rule["allowlist"] == ["github.com"]
    rule_id = rule["id"]

    duplicate = client.post(
        "/api/v1/egress-command-rules",
        json={"tool_name": tool, "command_prefix": "git ", "allowlist": ["github.com"]},
    )
    assert duplicate.status_code == 409

    invalid = client.post(
        "/api/v1/egress-command-rules",
        json={"tool_name": tool, "command_prefix": "curl ", "allowlist": ["evil.example"]},
    )
    assert invalid.status_code == 422

    listed = client.get("/api/v1/egress-command-rules", params={"tool_name": tool})
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [rule_id]

    updated = client.patch(
        f"/api/v1/egress-command-rules/{rule_id}",
        json={"allowlist": ["api.example.com"], "enabled": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["allowlist"] == ["api.example.com"]
    assert updated.json()["enabled"] is False

    deleted = client.delete(f"/api/v1/egress-command-rules/{rule_id}")
    assert deleted.status_code == 204
    assert client.get("/api/v1/egress-command-rules", params={"tool_name": tool}).json()["items"] == []

    with SessionLocal() as db:
        actions = {
            row.action
            for row in db.scalars(select(AuditLog).where(AuditLog.action.like("egress.command_rule.%"))).all()
        }
    assert {
        "egress.command_rule.create",
        "egress.command_rule.update",
        "egress.command_rule.delete",
    } <= actions
