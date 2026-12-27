"""平台级策略模板：在线 CRUD、版本快照与租户覆盖。"""

from __future__ import annotations

from app.core.tenancy import DEFAULT_TENANT
from app.db.session import SessionLocal
from app.services.identity.api_keys import ApiKeyService


def _platform_headers() -> dict[str, str]:
    with SessionLocal() as db:
        key, raw = ApiKeyService(db).create(
            name="platform-template-admin", role="admin", tenant_id=DEFAULT_TENANT
        )
        key.is_platform_admin = True
        db.commit()
    return {"Authorization": f"Bearer {raw}"}


def _policy(name: str = "模板策略") -> dict:
    return {
        "name": name,
        "direction": "input",
        "action": "block",
        "rules": [{"name": "foo", "pattern": "foo"}],
    }


def test_platform_admin_template_crud_and_versions(client):
    headers = _platform_headers()
    created = client.post(
        "/api/v1/guardrails/policy-templates",
        json={"name": "自定义模板", "description": "初版", "policies": [_policy()]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    template = created.json()
    assert template["version"] == 1
    assert template["is_builtin"] is False
    assert template["policy_count"] == 1

    updated = client.patch(
        f"/api/v1/guardrails/policy-templates/{template['id']}",
        json={"description": "二版", "enabled": False},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2
    assert updated.json()["enabled"] is False

    versions = client.get(
        f"/api/v1/guardrails/policy-templates/{template['id']}/versions",
        headers=headers,
    )
    assert versions.status_code == 200, versions.text
    assert [item["version"] for item in versions.json()] == [2, 1]

    restored = client.post(
        f"/api/v1/guardrails/policy-templates/{template['id']}/versions/1/restore",
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["version"] == 3
    assert restored.json()["description"] == "初版"

    assert (
        client.post(
            "/api/v1/guardrails/policy-templates",
            json={"name": "无权限", "policies": [_policy("无权限")]},
        ).status_code
        == 403
    )

    builtin = client.delete("/api/v1/guardrails/policy-templates/pii-redact", headers=headers)
    assert builtin.status_code == 409, builtin.text
    deleted = client.delete(
        f"/api/v1/guardrails/policy-templates/{template['id']}", headers=headers
    )
    assert deleted.status_code == 204, deleted.text


def test_tenant_template_override(client):
    listed = client.get("/api/v1/guardrails/policy-templates").json()["templates"]
    pii = next(item for item in listed if item["id"] == "pii-redact")
    assert pii["is_builtin"] is True
    assert pii["version"] == 1
    assert pii["overridden"] is False

    disabled = client.put(
        "/api/v1/guardrails/policy-templates/pii-redact/override",
        json={"enabled": False},
    )
    assert disabled.status_code == 200, disabled.text
    blocked = client.post("/api/v1/guardrails/policy-templates/pii-redact/apply")
    assert blocked.status_code == 422, blocked.text

    override = client.put(
        "/api/v1/guardrails/policy-templates/pii-redact/override",
        json={"enabled": True, "policies": [_policy("租户自定义策略")]},
    )
    assert override.status_code == 200, override.text
    assert override.json()["policies"][0]["name"] == "租户自定义策略"
    listed = client.get("/api/v1/guardrails/policy-templates").json()["templates"]
    pii = next(item for item in listed if item["id"] == "pii-redact")
    assert pii["overridden"] is True
    assert pii["policies"][0]["name"] == "租户自定义策略"

    applied = client.post("/api/v1/guardrails/policy-templates/pii-redact/apply")
    assert applied.status_code == 200, applied.text
    names = {item["name"] for item in client.get("/api/v1/guardrails/policies").json()}
    assert "租户自定义策略" in names

    bad = client.put(
        "/api/v1/guardrails/policy-templates/pii-redact/override",
        json={
            "enabled": True,
            "policies": [
                {"name": "坏", "direction": "input", "action": "block", "rules": []}
            ],
        },
    )
    assert bad.status_code == 422, bad.text

    removed = client.delete("/api/v1/guardrails/policy-templates/pii-redact/override")
    assert removed.status_code == 200, removed.text
    listed = client.get("/api/v1/guardrails/policy-templates").json()["templates"]
    pii = next(item for item in listed if item["id"] == "pii-redact")
    assert pii["overridden"] is False
