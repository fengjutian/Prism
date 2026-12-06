"""引导口令的 secret 文件来源。

守住四条边界：

1. 只配文件时能建号，且末尾换行被去掉（`echo pw > f` 的常见形态）；
2. **两个来源同时配置必须报错**——安静地二选一会让运维以为生效的是另一条；
3. 文件读不到 / 为空必须**启动失败**，而不是静默回落成「不建号」；
4. 状态端点要如实反映文件里的口令（包括「仍是默认口令」）。

解析函数刻意不做缓存（见 `core/secret_files.py`），所以这里可以直接
`monkeypatch.setattr(settings, ...)` 改配置。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.secret_files import BootstrapConfigError, resolve_bootstrap_admin_password
from app.db.session import SessionLocal
from app.models.entities import Membership, User
from app.services.identity.password_auth import PasswordAuthService


@pytest.fixture(autouse=True)
def _clean_setup_state():
    """每个用例前后把「未初始化」这个前提摆平。"""
    with SessionLocal() as db:
        db.query(Membership).filter(Membership.role == "admin").delete(synchronize_session=False)
        db.query(User).filter(User.subject.like("local:%")).delete(synchronize_session=False)
        db.commit()
    yield
    with SessionLocal() as db:
        db.query(Membership).filter(Membership.role == "admin").delete(synchronize_session=False)
        db.query(User).filter(User.subject.like("local:%")).delete(synchronize_session=False)
        db.commit()


@pytest.fixture(autouse=True)
def _no_ambient_password(monkeypatch):
    """默认把两个来源都清空：用例自己声明它要测哪一条。"""
    monkeypatch.setattr(settings, "bootstrap_admin_password", "")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", "")


def _write_secret(path, content: str):
    path.write_text(content, encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# 1. 解析规则
# ---------------------------------------------------------------------------


def test_resolves_from_environment_when_no_file(monkeypatch):
    monkeypatch.setattr(settings, "bootstrap_admin_password", "env-secret")
    assert resolve_bootstrap_admin_password() == "env-secret"


def test_resolves_from_file_and_strips_trailing_newline(tmp_path, monkeypatch):
    path = _write_secret(tmp_path / "admin-password", "file-secret\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)
    assert resolve_bootstrap_admin_password() == "file-secret"


def test_file_password_keeps_inner_whitespace(tmp_path, monkeypatch):
    """口令里的空格是口令的一部分，只吃末尾换行。"""
    path = _write_secret(tmp_path / "admin-password", " two words \r\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)
    assert resolve_bootstrap_admin_password() == " two words "


def test_rejects_when_both_sources_configured(tmp_path, monkeypatch):
    path = _write_secret(tmp_path / "admin-password", "file-secret\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)
    monkeypatch.setattr(settings, "bootstrap_admin_password", "env-secret")
    with pytest.raises(BootstrapConfigError, match="只能配置一个"):
        resolve_bootstrap_admin_password()


def test_missing_file_fails_loudly(tmp_path, monkeypatch):
    missing = str(tmp_path / "nope")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", missing)
    with pytest.raises(BootstrapConfigError, match="读不到"):
        resolve_bootstrap_admin_password()


def test_empty_file_fails_loudly(tmp_path, monkeypatch):
    path = _write_secret(tmp_path / "admin-password", "\n\r\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)
    with pytest.raises(BootstrapConfigError, match="空的"):
        resolve_bootstrap_admin_password()


def test_unconfigured_returns_empty_string():
    """两个来源都空 = 不建号，进台走首启向导。"""
    assert resolve_bootstrap_admin_password() == ""


# ---------------------------------------------------------------------------
# 2. 与建号 / 登录链路接通
# ---------------------------------------------------------------------------


def test_bootstrap_admin_is_created_from_file(tmp_path, monkeypatch, client):
    path = _write_secret(tmp_path / "admin-password", "s3cret-from-file\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)

    with SessionLocal() as db:
        PasswordAuthService(db).ensure_bootstrap_admin()

    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": "admin", "password": "s3cret-from-file"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["access_token"].startswith("sess_")


def test_login_rejects_password_with_trailing_newline(tmp_path, monkeypatch, client):
    """换行只是文件格式，不是口令的一部分。"""
    path = _write_secret(tmp_path / "admin-password", "s3cret-from-file\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)

    with SessionLocal() as db:
        PasswordAuthService(db).ensure_bootstrap_admin()

    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": "admin", "password": "s3cret-from-file\n"},
    )
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# 3. 状态端点如实反映
# ---------------------------------------------------------------------------


def test_status_flags_default_password_from_file(tmp_path, monkeypatch, client):
    path = _write_secret(tmp_path / "admin-password", "admin\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)

    body = client.get("/api/v1/setup/status").json()
    assert body["bootstrap_password_is_default"] is True
    assert body["password_login_available"] is True


def test_status_reports_password_login_available_from_file(tmp_path, monkeypatch, client):
    path = _write_secret(tmp_path / "admin-password", "long-enough-secret\n")
    monkeypatch.setattr(settings, "bootstrap_admin_password_file", path)

    body = client.get("/api/v1/setup/status").json()
    assert body["bootstrap_password_is_default"] is False
    assert body["password_login_available"] is True
