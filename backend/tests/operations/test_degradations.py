"""降级登记表。

守住五条边界：

1. **登记表就是全量**：接口返回的 id 集合必须与 `CAPABILITIES` 一致，
   加了一项却忘了登记会在这里被抓住；
2. **缺依赖 = degraded，不是 500**：探测失败不能让看板自己挂掉；
3. **默认关闭 ≠ 故障**：`BROWSER_ENABLED=false` 是产品决定，报 `disabled`；
4. **四态不糊成布尔**：`available` / `degraded` / `disabled` / `unknown` 分开；
5. **只读**：不写库、不发外部请求。
"""

from __future__ import annotations

from app.core.config import settings
from app.services.operations import degradations


def _by_id(report: dict) -> dict[str, dict]:
    return {item["id"]: item for item in report["capabilities"]}


# ---------------------------------------------------------------------------
# 1. 登记表完整性
# ---------------------------------------------------------------------------


def test_endpoint_returns_every_registered_capability(client):
    response = client.get("/api/v1/operations/degradations")
    assert response.status_code == 200, response.text

    body = response.json()
    assert {item["id"] for item in body["capabilities"]} == {
        capability.id for capability in degradations.CAPABILITIES
    }
    assert body["summary"]["total"] == len(degradations.CAPABILITIES)
    assert set(body["summary"]) == {"total", "available", "degraded", "disabled", "unknown"}


def test_capability_ids_are_unique():
    """id 是前端与告警的锚点，重复会让「点了没反应」。"""
    ids = [capability.id for capability in degradations.CAPABILITIES]
    assert len(ids) == len(set(ids))


def test_every_capability_documents_a_fix_and_a_location():
    """只报「坏了」不报「怎么修」，运维还得自己翻代码。"""
    for capability in degradations.CAPABILITIES:
        assert capability.fix, capability.id
        assert capability.location.startswith("backend/"), capability.id


# ---------------------------------------------------------------------------
# 2. 缺依赖 → degraded
# ---------------------------------------------------------------------------


def test_missing_multipart_is_degraded_not_an_error(client, monkeypatch):
    monkeypatch.setattr("app.api.uploads.multipart_available", lambda: False)

    response = client.get("/api/v1/operations/degradations")
    assert response.status_code == 200, response.text

    item = _by_id(response.json())["upload.multipart"]
    assert item["status"] == "degraded"
    assert "501" in item["reason"]


def test_missing_secrets_key_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["governance.secrets"]
    assert item["status"] == "degraded"
    assert "SECRETS_KEY" in item["reason"]
    assert "503" in item["reason"]


def test_configured_secrets_key_is_available(client, monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", "x" * 44)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["governance.secrets"]
    assert item["status"] == "available"


# ---------------------------------------------------------------------------
# 3. 默认关闭 ≠ 故障
# ---------------------------------------------------------------------------


def test_browser_disabled_by_config_is_not_a_fault(client, monkeypatch):
    monkeypatch.setattr("app.services.browser.profiles.browser_enabled", lambda: False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["tools.browser"]
    assert item["status"] == "disabled"


def test_browser_enabled_without_package_is_degraded(client, monkeypatch):
    monkeypatch.setattr("app.services.browser.profiles.browser_enabled", lambda: True)
    monkeypatch.setattr(degradations, "_module_available", lambda name: False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["tools.browser"]
    assert item["status"] == "degraded"
    assert "octop-browser" in item["reason"]


# ---------------------------------------------------------------------------
# 4. 探测失败不拖垮整张表
# ---------------------------------------------------------------------------


def test_probe_failure_degrades_to_unknown(client, monkeypatch):
    def boom() -> degradations.ProbeResult:
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(
        degradations,
        "CAPABILITIES",
        (degradations.Capability(
            id="test.boom",
            area="测试",
            label="会炸的探测",
            location="backend/app/services/operations/degradations.py",
            fix="无需修复",
            probe=boom,
        ),),
    )

    response = client.get("/api/v1/operations/degradations")
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["capabilities"][0]["status"] == "unknown"
    assert body["summary"]["unknown"] == 1
