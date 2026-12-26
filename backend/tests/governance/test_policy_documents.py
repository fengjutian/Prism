"""声明式策略的导出/导入、版本快照与平台模板。"""

from __future__ import annotations

from app.core.config import settings


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)


def _regex_policy(client, name: str = "导出策略", **overrides) -> dict:
    payload = {
        "name": name,
        "direction": "input",
        "action": "block",
        "rules": [{"name": "foo", "pattern": "foo"}],
    }
    payload.update(overrides)
    response = client.post("/api/v1/guardrails/policies", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _model_policy(client, name: str = "导出模型策略") -> dict:
    response = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": name,
            "direction": "output",
            "action": "log",
            "kind": "model",
            "model": "guard-model",
            "config": {"prompt": "判断输出是否违规。"},
            "failure_policy": "fail_closed",
            "timeout_seconds": 8,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_export_import_round_trip(client, monkeypatch):
    _enable(monkeypatch)
    _regex_policy(client)
    _model_policy(client)

    export = client.get("/api/v1/guardrails/policies/export").json()
    assert export["format_version"] == 1
    names = {item["name"] for item in export["policies"]}
    assert names == {"导出策略", "导出模型策略"}
    model_doc = next(item for item in export["policies"] if item["name"] == "导出模型策略")
    assert model_doc["kind"] == "model"
    assert model_doc["failure_policy"] == "fail_closed"
    assert model_doc["timeout_seconds"] == 8

    # 删掉后从导出文档导入回来
    for item in client.get("/api/v1/guardrails/policies").json():
        assert client.delete(f"/api/v1/guardrails/policies/{item['id']}").status_code == 204
    result = client.post("/api/v1/guardrails/policies/import", json=export).json()
    assert result["created"] == 2
    assert result["updated"] == 0
    assert result["snapshot_version"] == 1
    restored = {item["name"] for item in client.get("/api/v1/guardrails/policies").json()}
    assert restored == names


def test_import_replace_removes_absent_policies(client, monkeypatch):
    _enable(monkeypatch)
    _regex_policy(client, "保留")
    _regex_policy(client, "删除")
    document = {
        "format_version": 1,
        "replace": True,
        "policies": [
            {
                "name": "保留",
                "direction": "input",
                "action": "log",
                "rules": [{"name": "foo", "pattern": "foo"}],
            }
        ],
    }
    response = client.post("/api/v1/guardrails/policies/import", json=document)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["updated"] == 1 and body["created"] == 0
    names = {item["name"] for item in client.get("/api/v1/guardrails/policies").json()}
    assert names == {"保留"}


def test_import_rejects_invalid_document_without_side_effects(client, monkeypatch):
    _enable(monkeypatch)
    _regex_policy(client, "已有")
    bad = {
        "format_version": 1,
        "policies": [
            {
                "name": "坏策略",
                "direction": "input",
                "action": "block",
                "rules": [{"name": "x", "pattern": "(["}],
            }
        ],
    }
    response = client.post("/api/v1/guardrails/policies/import", json=bad)
    assert response.status_code == 422, response.text
    names = {item["name"] for item in client.get("/api/v1/guardrails/policies").json()}
    assert names == {"已有"}
    assert client.get("/api/v1/guardrails/policy-snapshots").json() == []


def test_snapshot_and_restore(client, monkeypatch):
    _enable(monkeypatch)
    _regex_policy(client, "版本一")
    created = client.post(
        "/api/v1/guardrails/policy-snapshots", json={"note": "手动基线"}
    )
    assert created.status_code == 201, created.text
    snapshot = created.json()
    assert snapshot["version"] == 1
    assert snapshot["policy_count"] == 1
    assert snapshot["note"] == "手动基线"

    _regex_policy(client, "版本二")
    detail = client.get(f"/api/v1/guardrails/policy-snapshots/{snapshot['id']}").json()
    assert [item["name"] for item in detail["payload"]] == ["版本一"]

    restored = client.post(f"/api/v1/guardrails/policy-snapshots/{snapshot['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["restored"] == 1
    assert restored.json()["snapshot_version"] == 2

    names = {item["name"] for item in client.get("/api/v1/guardrails/policies").json()}
    assert names == {"版本一"}
    versions = [item["version"] for item in client.get("/api/v1/guardrails/policy-snapshots").json()]
    assert versions == [2, 1]


def test_policy_templates_are_listed_and_applied_idempotently(client, monkeypatch):
    _enable(monkeypatch)
    templates = client.get("/api/v1/guardrails/policy-templates").json()["templates"]
    assert any(item["id"] == "pii-redact" for item in templates)
    assert all(item["policy_count"] >= 1 for item in templates)

    first = client.post("/api/v1/guardrails/policy-templates/pii-redact/apply")
    assert first.status_code == 200, first.text
    assert first.json()["created"] == 3
    second = client.post("/api/v1/guardrails/policy-templates/pii-redact/apply").json()
    assert second["created"] == 0
    assert len(second["skipped"]) == 3
    assert client.post("/api/v1/guardrails/policy-templates/missing/apply").status_code == 404


def test_export_is_tenant_scoped(client, monkeypatch, tenant_key):
    _enable(monkeypatch)
    _regex_policy(client, "本租户")
    other = tenant_key("other")
    response = client.get(
        "/api/v1/guardrails/policies/export",
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["policies"] == []
