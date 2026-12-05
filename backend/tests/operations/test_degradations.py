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

from types import SimpleNamespace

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
        (
            degradations.Capability(
                id="test.boom",
                area="测试",
                label="会炸的探测",
                location="backend/app/services/operations/degradations.py",
                fix="无需修复",
                probe=boom,
            ),
        ),
    )

    response = client.get("/api/v1/operations/degradations")
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["capabilities"][0]["status"] == "unknown"
    assert body["summary"]["unknown"] == 1


# ---------------------------------------------------------------------------
# 5. 新增登记项：缺依赖 / 缺配置 / 刻意关闭
# ---------------------------------------------------------------------------


def test_new_deployment_capabilities_are_registered():
    """登记表就是全量：这几项是审计后补的，删掉会静默退化成「看不见」。"""
    ids = {capability.id for capability in degradations.CAPABILITIES}
    assert {
        "knowledge.pdf_parse",
        "knowledge.office_parse",
        "knowledge.embedding",
        "artifact.doc_preview",
        "artifact.fulltext_index",
        "tools.git",
        "identity.oauth",
        "identity.oidc",
        "governance.rate_limit",
        "identity.ldap",
        "observability.otlp",
    } <= ids


def test_missing_python_docx_degrades_doc_preview(client, monkeypatch):
    monkeypatch.setattr("app.services.artifacts.doc_edit.docx_available", lambda: False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["artifact.doc_preview"]
    assert item["status"] == "degraded"
    assert "python-docx" in item["reason"]
    assert "422" in item["reason"]


def test_missing_pdf_library_degrades_pdf_parse(client, monkeypatch):
    monkeypatch.setattr(degradations, "_module_available", lambda name: name != "pypdf")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.pdf_parse"]
    assert item["status"] == "degraded"
    assert "pypdf" in item["reason"]
    assert "501" in item["reason"]


def test_missing_office_parsers_degrade_office_parse(client, monkeypatch):
    monkeypatch.setattr(degradations, "_module_available", lambda name: name not in {"docx", "openpyxl"})

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.office_parse"]
    assert item["status"] == "degraded"
    assert "python-docx" in item["reason"]
    assert "openpyxl" in item["reason"]


def test_pytesseract_without_pdf_renderer_is_degraded(client, monkeypatch):
    """只装 pytesseract 能认图片，扫描版 PDF 仍不行——不能报 available。"""
    from app.services.knowledge_base import ocr as ocr_module

    class _FakeProvider:
        name = "pytesseract"

    monkeypatch.setattr(ocr_module, "get_ocr_provider", lambda: _FakeProvider())
    monkeypatch.setattr(degradations, "shutil", SimpleNamespace(which=lambda _: "/usr/bin/tesseract"))
    monkeypatch.setattr(degradations, "_module_available", lambda name: name != "pypdfium2")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.ocr"]
    assert item["status"] == "degraded"
    assert "pypdfium2" in item["reason"]


def test_ldap_disabled_by_default_is_not_a_fault(client, monkeypatch):
    monkeypatch.setattr(settings, "ldap_enabled", False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.ldap"]
    assert item["status"] == "disabled"


def test_ldap_enabled_without_config_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "ldap_enabled", True)
    monkeypatch.setattr(settings, "ldap_url", "")
    monkeypatch.setattr(settings, "ldap_user_dn_template", "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.ldap"]
    assert item["status"] == "degraded"
    assert "LDAP_URL" in item["reason"]
    assert "503" in item["reason"]


def test_ldap_configured_without_package_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "ldap_enabled", True)
    monkeypatch.setattr(settings, "ldap_url", "ldap://directory.example.com:389")
    monkeypatch.setattr(settings, "ldap_user_dn_template", "uid={username},ou=people,dc=example")
    monkeypatch.setattr(degradations, "_module_available", lambda name: name != "ldap3")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.ldap"]
    assert item["status"] == "degraded"
    assert "ldap3" in item["reason"]


def test_ldap_template_without_placeholder_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "ldap_enabled", True)
    monkeypatch.setattr(settings, "ldap_url", "ldap://directory.example.com:389")
    monkeypatch.setattr(settings, "ldap_user_dn_template", "ou=people,dc=example")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.ldap"]
    assert item["status"] == "degraded"
    assert "{username}" in item["reason"]


def test_otlp_disabled_by_default_is_not_a_fault(client, monkeypatch):
    monkeypatch.setattr(settings, "otel_enabled", False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["observability.otlp"]
    assert item["status"] == "disabled"


def test_otlp_enabled_without_endpoint_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "otel_enabled", True)
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["observability.otlp"]
    assert item["status"] == "degraded"
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" in item["reason"]


def test_otlp_without_exporter_package_is_degraded(client, monkeypatch):
    """开着 OTEL、填了地址、但没装 exporter：span 与指标会被静默丢弃。"""
    monkeypatch.setattr(settings, "otel_enabled", True)
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "http://collector:4318")
    monkeypatch.setattr(
        degradations,
        "_module_available",
        lambda name: not name.startswith("opentelemetry.exporter"),
    )

    item = _by_id(client.get("/api/v1/operations/degradations").json())["observability.otlp"]
    assert item["status"] == "degraded"
    assert "opentelemetry-exporter-otlp" in item["reason"]


# ---------------------------------------------------------------------------
# 6. 第二批：系统二进制与可选嵌入后端
# ---------------------------------------------------------------------------


def test_missing_git_degrades_repository_tools(client, monkeypatch):
    monkeypatch.setattr("app.services.git.repo.git_available", lambda: False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["tools.git"]
    assert item["status"] == "degraded"
    assert "git" in item["reason"]
    assert "501" in item["reason"]


def test_pytesseract_without_tesseract_binary_is_degraded(client, monkeypatch):
    """pytesseract 只是胶水，系统没有 tesseract 时所有 OCR 都会失败。"""
    from app.services.knowledge_base import ocr as ocr_module

    class _FakeProvider:
        name = "pytesseract"

    monkeypatch.setattr(ocr_module, "get_ocr_provider", lambda: _FakeProvider())
    monkeypatch.setattr(degradations, "shutil", SimpleNamespace(which=lambda _: None))

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.ocr"]
    assert item["status"] == "degraded"
    assert "tesseract" in item["reason"]


def test_default_embedding_backend_is_available(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "local-hash")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.embedding"]
    assert item["status"] == "available"


def test_onnx_embedding_missing_dependencies_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "onnx")
    monkeypatch.setattr(settings, "knowledge_onnx_model_path", "")
    monkeypatch.setattr(settings, "knowledge_onnx_tokenizer_path", "")
    monkeypatch.setattr(degradations, "_module_available", lambda name: name != "tokenizers")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.embedding"]
    assert item["status"] == "degraded"
    assert "tokenizers" in item["reason"]
    assert "424" in item["reason"]


def test_onnx_embedding_with_dependencies_and_files_is_available(client, monkeypatch, tmp_path):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"onnx")
    tokenizer = tmp_path / "tokenizer.json"
    tokenizer.write_bytes(b"{}")

    monkeypatch.setattr(settings, "knowledge_embedding_backend", "onnx")
    monkeypatch.setattr(settings, "knowledge_onnx_model_path", str(model))
    monkeypatch.setattr(settings, "knowledge_onnx_tokenizer_path", str(tokenizer))
    monkeypatch.setattr(degradations, "_module_available", lambda name: True)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.embedding"]
    assert item["status"] == "available"


def test_unknown_embedding_backend_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "banana")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.embedding"]
    assert item["status"] == "degraded"
    assert "banana" in item["reason"]


def test_remote_embedding_missing_key_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "remote")
    monkeypatch.setattr(settings, "knowledge_remote_embedding_base_url", "https://api.example.com/v1")
    monkeypatch.setattr(settings, "knowledge_remote_embedding_model", "text-embedding-3-small")
    monkeypatch.setattr(settings, "knowledge_remote_embedding_api_key", "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["knowledge.embedding"]
    assert item["status"] == "degraded"
    assert "API_KEY" in item["reason"]


def test_artifact_fts_disabled_by_config_is_not_a_fault(client, monkeypatch):
    monkeypatch.setattr(settings, "artifact_index_enabled", False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["artifact.fulltext_index"]
    assert item["status"] == "disabled"
    assert "ARTIFACT_INDEX_ENABLED" in item["reason"]


def test_artifact_fts_without_sqlite_support_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "artifact_index_enabled", True)
    monkeypatch.setattr(settings, "artifact_fts_enabled", True)
    monkeypatch.setattr(degradations, "_sqlite_has_fts5", lambda: False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["artifact.fulltext_index"]
    assert item["status"] == "degraded"
    assert "FTS5" in item["reason"]


def test_artifact_fts_with_sqlite_support_is_available(client, monkeypatch):
    monkeypatch.setattr(settings, "artifact_index_enabled", True)
    monkeypatch.setattr(settings, "artifact_fts_enabled", True)
    monkeypatch.setattr(degradations, "_sqlite_has_fts5", lambda: True)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["artifact.fulltext_index"]
    assert item["status"] == "available"


# ---------------------------------------------------------------------------
# 7. 登录方式与限流：配了一半比没配更坏
# ---------------------------------------------------------------------------


def test_oauth_disabled_by_default_is_not_a_fault(client, monkeypatch):
    monkeypatch.setattr(settings, "oauth_login_enabled", False)

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.oauth"]
    assert item["status"] == "disabled"


def test_oauth_enabled_without_config_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "oauth_login_enabled", True)
    for field in (
        "oauth_authorize_url",
        "oauth_token_url",
        "oauth_userinfo_url",
        "oauth_client_id",
        "oauth_client_secret",
    ):
        monkeypatch.setattr(settings, field, "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.oauth"]
    assert item["status"] == "degraded"
    assert "OAUTH_CLIENT_SECRET" in item["reason"]
    assert "503" in item["reason"]


def test_oauth_fully_configured_is_available(client, monkeypatch):
    monkeypatch.setattr(settings, "oauth_login_enabled", True)
    monkeypatch.setattr(settings, "oauth_authorize_url", "https://idp.example.com/authorize")
    monkeypatch.setattr(settings, "oauth_token_url", "https://idp.example.com/token")
    monkeypatch.setattr(settings, "oauth_userinfo_url", "https://idp.example.com/userinfo")
    monkeypatch.setattr(settings, "oauth_client_id", "client")
    monkeypatch.setattr(settings, "oauth_client_secret", "secret")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.oauth"]
    assert item["status"] == "available"


def test_oidc_unconfigured_is_disabled(client, monkeypatch):
    for field in ("oidc_issuer", "oidc_audience", "oidc_jwks_url"):
        monkeypatch.setattr(settings, field, "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.oidc"]
    assert item["status"] == "disabled"


def test_oidc_partially_configured_is_degraded(client, monkeypatch):
    """只配了 issuer、忘了 JWKS：JWT 登录会 401，比完全没配更难排查。"""
    monkeypatch.setattr(settings, "oidc_issuer", "https://idp.example.com")
    monkeypatch.setattr(settings, "oidc_audience", "agent-platform")
    monkeypatch.setattr(settings, "oidc_jwks_url", "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.oidc"]
    assert item["status"] == "degraded"
    assert "OIDC_JWKS_URL" in item["reason"]
    assert "401" in item["reason"]


def test_oidc_fully_configured_is_available(client, monkeypatch):
    monkeypatch.setattr(settings, "oidc_issuer", "https://idp.example.com")
    monkeypatch.setattr(settings, "oidc_audience", "agent-platform")
    monkeypatch.setattr(settings, "oidc_jwks_url", "https://idp.example.com/.well-known/jwks.json")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["identity.oidc"]
    assert item["status"] == "available"


def test_in_memory_rate_limit_is_available(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_backend", "memory")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["governance.rate_limit"]
    assert item["status"] == "available"


def test_redis_rate_limit_without_url_is_degraded(client, monkeypatch):
    """配了 redis 却没给地址：每个请求都会 500，这不是「降级运行」。"""
    monkeypatch.setattr(settings, "rate_limit_backend", "redis")
    monkeypatch.setattr(settings, "redis_url", "")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["governance.rate_limit"]
    assert item["status"] == "degraded"
    assert "REDIS_URL" in item["reason"]
    assert "500" in item["reason"]


def test_unknown_rate_limit_backend_is_degraded(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_backend", "memcached")

    item = _by_id(client.get("/api/v1/operations/degradations").json())["governance.rate_limit"]
    assert item["status"] == "degraded"
    assert "memcached" in item["reason"]
