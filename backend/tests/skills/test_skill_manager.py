"""技能管理工具与技能来源服务。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Skill, ToolDefinition
from app.services.governance.policy import PolicyEngine
from app.services.skills_catalog import skill_source
from app.services.skills_catalog.builtin_skills import ensure_builtin_capabilities
from app.services.tooling.builtin import skills as skill_tools

SKILL_MD = """---
name: demo-skill
description: 一个用来测试的技能。
---

正文。
"""


@pytest.fixture
def db_session(client):
    """一个带租户上下文的数据库会话。

    租户上下文是必需的：ORM 的租户过滤靠 contextvar，不设的话查不到行。
    """
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            yield db
    finally:
        reset_tenant(token)


def _zip_with_skill(target: Path, name: str = "SKILL.md", body: str = SKILL_MD) -> Path:
    """做一个只含 SKILL.md 的 zip。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr(name, body)
    return target


# ---------------------------------------------------------------------------
# SSRF 防护
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://localhost:8000/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/",
    ],
)
def test_private_and_loopback_urls_are_rejected(url):
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._assert_public_url(url)


def test_public_url_is_allowed():
    # 公网 IP 字面量不做 DNS 查询，应当直接放行。
    skill_source._assert_public_url("https://93.184.216.34/skills/demo.zip")


def test_credentials_in_url_are_rejected():
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._assert_public_url("https://user:pass@example.com/a.zip")


def test_non_http_scheme_is_rejected():
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._assert_public_url("file:///etc/passwd")


def test_private_hosts_can_be_allowed_explicitly(monkeypatch):
    monkeypatch.setattr(settings, "skill_source_allow_private_hosts", True)
    skill_source._assert_public_url("http://10.0.0.5/internal")


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest",
        "http://10.0.0.5/repo.git",
        "ssh://git@127.0.0.1/repo",
        "git://192.168.1.1/repo",
        "http://100.64.0.1/repo.git",
    ],
)
def test_clone_urls_to_internal_hosts_are_rejected(url):
    """`git+` / `*.git` 以前绕过公网校验，这里锁住克隆路径的地址检查。"""
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._assert_clone_url(url)


def test_public_clone_urls_are_allowed():
    skill_source._assert_clone_url("https://93.184.216.34/repo.git")
    # ssh 的 user 是协议的一部分（git@），不应该按「URL 带凭证」拒绝。
    skill_source._assert_clone_url("ssh://git@93.184.216.34/repo")


def test_clone_url_with_password_is_rejected():
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._assert_clone_url("ssh://git:secret@example.com/repo")


# ---------------------------------------------------------------------------
# 解包安全
# ---------------------------------------------------------------------------


def test_archive_path_escape_is_rejected():
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._safe_relative("../../etc/passwd")
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._safe_relative("/etc/passwd")


def test_symlink_in_zip_is_rejected(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._extract_zip(archive, tmp_path / "out")


def test_zip_with_too_many_files_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_source, "MAX_FILES", 1)
    archive = _zip_with_skill(tmp_path / "many.zip")
    with zipfile.ZipFile(archive, "a") as zf:
        zf.writestr("extra.md", "x")
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._extract_zip(archive, tmp_path / "out")


def test_skill_without_manifest_is_rejected(tmp_path):
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._manifest("没有文件头")


def test_manifest_missing_description_is_rejected():
    with pytest.raises(skill_source.SkillSourceError):
        skill_source._manifest("---\nname: x\n---\n正文\n")


# ---------------------------------------------------------------------------
# 来源收集
# ---------------------------------------------------------------------------


def test_local_path_source_is_rejected():
    """本地路径 = 让后端进程读服务器上的文件，不能接受。"""
    with pytest.raises(skill_source.SkillSourceError):
        skill_source.collect_candidates("C:/Windows/System32")


def test_empty_source_is_rejected():
    with pytest.raises(skill_source.SkillSourceError):
        skill_source.collect_candidates("   ")


def test_zip_url_source_yields_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_source, "_assert_public_url", lambda url: None)

    def fake_download(url: str, target: Path) -> None:
        _zip_with_skill(target)

    monkeypatch.setattr(skill_source, "_download", fake_download)
    candidates = skill_source.collect_candidates("https://example.com/demo.zip", workdir=tmp_path / "work")
    assert len(candidates) == 1
    assert candidates[0].name == "demo-skill"
    assert candidates[0].description == "一个用来测试的技能。"
    assert candidates[0].source == "url:https://example.com/demo.zip"
    assert (candidates[0].root / "SKILL.md").is_file()


def test_skillhub_source_uses_the_market(tmp_path, monkeypatch):
    hub = tmp_path / "hub"
    (hub / "demo-skill").mkdir(parents=True)
    (hub / "demo-skill" / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    monkeypatch.setenv("SKILL_HUB_DIR", str(hub))

    candidates = skill_source.collect_candidates("skillhub:demo-skill", workdir=tmp_path / "work")
    assert len(candidates) == 1
    assert candidates[0].name == "demo-skill"
    assert candidates[0].source == "hub:demo-skill"


def test_unknown_skillhub_entry_is_not_found(tmp_path, monkeypatch):
    hub = tmp_path / "hub"
    hub.mkdir(parents=True)
    monkeypatch.setenv("SKILL_HUB_DIR", str(hub))
    with pytest.raises(skill_source.SkillSourceError):
        skill_source.collect_candidates("skillhub:nope", workdir=tmp_path / "work")


# ---------------------------------------------------------------------------
# 工具注册
# ---------------------------------------------------------------------------


def test_skill_tools_are_not_registered_without_the_switch(client, db_session):
    """默认**不注册**：这一组工具是执行能力，平台不替所有人默认开一个。"""
    assert settings.skill_manager_tools_enabled is False
    ensure_builtin_capabilities(db_session)
    names = [row.name for row in db_session.query(ToolDefinition).all()]
    assert not any(name.startswith("skill.") for name in names)


def test_skill_tools_need_a_policy_rule_to_be_visible(client, db_session):
    """注册了也不等于能用：策略仍然 deny-by-default。"""
    created = skill_tools.ensure_skill_tools(db_session)
    assert set(created) == set(skill_tools.SKILL_TOOL_NAMES)
    engine = PolicyEngine(db_session)
    for name in skill_tools.SKILL_TOOL_NAMES:
        row = db_session.query(ToolDefinition).filter(ToolDefinition.name == name).one()
        assert row.execution_type == "builtin"
        assert row.enabled is True
        assert engine.evaluate(agent_id=None, tool_name=name).allowed is False


def test_skill_tools_registration_is_idempotent(client, db_session):
    skill_tools.ensure_skill_tools(db_session)
    assert skill_tools.ensure_skill_tools(db_session) == []


# ---------------------------------------------------------------------------
# 工具行为
# ---------------------------------------------------------------------------


def test_list_tool_lists_installed_skills(client, db_session):
    client.post(
        "/api/v1/skills",
        json={"name": "polite", "description": "客气", "instructions": "说人话"},
    )
    result = skill_tools.run_skill_tool(db_session, skill_tools.SKILL_LIST_TOOL, {})
    assert result["count"] == 1
    assert result["skills"][0]["name"] == "polite"


def test_install_tool_installs_from_a_zip(client, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(skill_source, "_assert_public_url", lambda url: None)

    def fake_download(url: str, target: Path) -> None:
        _zip_with_skill(target)

    monkeypatch.setattr(skill_source, "_download", fake_download)
    result = skill_tools.run_skill_tool(
        db_session,
        skill_tools.SKILL_INSTALL_TOOL,
        {"source": "https://example.com/demo.zip"},
    )
    assert result["count"] == 1
    assert result["installed"][0]["name"] == "demo-skill"
    row = db_session.query(Skill).filter(Skill.name == "demo-skill").one()
    assert row.package_source == "url:https://example.com/demo.zip"


def test_install_tool_refuses_to_overwrite(client, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(skill_source, "_assert_public_url", lambda url: None)

    def fake_download(url: str, target: Path) -> None:
        _zip_with_skill(target)

    monkeypatch.setattr(skill_source, "_download", fake_download)
    skill_tools.run_skill_tool(
        db_session,
        skill_tools.SKILL_INSTALL_TOOL,
        {"source": "https://example.com/demo.zip"},
    )
    with pytest.raises(AppError) as excinfo:
        skill_tools.run_skill_tool(
            db_session,
            skill_tools.SKILL_INSTALL_TOOL,
            {"source": "https://example.com/demo.zip"},
        )
    assert getattr(excinfo.value, "status_code", None) == 409


def test_remove_tool_refuses_when_referenced(client, db_session, agent):
    client.post(
        "/api/v1/skills",
        json={"name": "polite", "description": "客气", "instructions": "说人话"},
    )
    client.patch(f"/api/v1/agents/{agent['id']}", json={"skill_names": ["polite"]})
    with pytest.raises(AppError) as excinfo:
        skill_tools.run_skill_tool(db_session, skill_tools.SKILL_REMOVE_TOOL, {"name": "polite"})
    assert getattr(excinfo.value, "status_code", None) == 409


def test_remove_tool_deletes_unreferenced_skill(client, db_session):
    client.post(
        "/api/v1/skills",
        json={"name": "polite", "description": "客气", "instructions": "说人话"},
    )
    result = skill_tools.run_skill_tool(db_session, skill_tools.SKILL_REMOVE_TOOL, {"name": "polite"})
    assert result["removed"] == "polite"
    assert db_session.query(Skill).filter(Skill.name == "polite").count() == 0


def test_inspect_tool_does_not_install(client, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(skill_source, "_assert_public_url", lambda url: None)

    def fake_download(url: str, target: Path) -> None:
        _zip_with_skill(target)

    monkeypatch.setattr(skill_source, "_download", fake_download)
    result = skill_tools.run_skill_tool(
        db_session,
        skill_tools.SKILL_INSPECT_TOOL,
        {"source": "https://example.com/demo.zip"},
    )
    assert result["count"] == 1
    assert result["skills"][0]["name"] == "demo-skill"
    # 只检查，不写入。
    assert db_session.query(Skill).filter(Skill.name == "demo-skill").count() == 0


def test_unknown_tool_name_is_rejected(client, db_session):
    with pytest.raises(AppError):
        skill_tools.run_skill_tool(db_session, "skill.nope", {})


# ---------------------------------------------------------------------------
# 内置技能
# ---------------------------------------------------------------------------


def test_skill_manager_builtin_is_discoverable():
    from app.services.skills_catalog.builtin_skills import discover_builtin_skills

    names = {item.name for item in discover_builtin_skills()}
    assert "skill-manager" in names
    assert "office-documents" in names
