"""内置技能与内置 Office 能力（office.exec）。

覆盖三件事：
1. 开关语义——没配 `EXECUTOR_OFFICE_IMAGE` 就不播种任何东西；
2. 播种语义——幂等、不覆盖用户改过的内容、默认停用；
3. 契约——技能正文、Dockerfile、工具常量引用的是**同一个**预览脚本路径。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Skill, ToolDefinition
from app.services.skills_catalog.builtin_skills import (
    BUILTIN_REQUIREMENTS,
    builtin_requirement_met,
    discover_builtin_skills,
    ensure_builtin_capabilities,
    ensure_builtin_skills,
)
from app.services.skills_catalog.skill_import import parse_skill_markdown
from app.services.skills_catalog.skill_paths import render_skill_paths
from app.services.tooling.office.shared.execution import (
    OFFICE_EXEC_TOOL_NAME,
    OFFICE_RENDER_SCRIPT,
    ensure_office_exec_tool,
)
from app.services.tooling.office.shared.templates import OFFICE_TEMPLATES_ROOT

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILLS_ROOT = REPO_ROOT / "backend" / "app" / "builtin_skills"
SKILL_DIR = SKILLS_ROOT / "office-documents"
RENDER_SCRIPT = SKILL_DIR / "scripts" / "render.py"
DOCKERFILE = REPO_ROOT / "docker" / "executor-office" / "Dockerfile"

OFFICE_IMAGE = "prism/executor-office:test"


@pytest.fixture
def office_enabled(monkeypatch):
    monkeypatch.setattr(settings, "executor_office_image", OFFICE_IMAGE)
    return OFFICE_IMAGE


def _load_render_module():
    spec = importlib.util.spec_from_file_location("office_render_script", RENDER_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 未配置执行器时仍显示技能
# ---------------------------------------------------------------------------


def test_builtin_skills_are_seeded_disabled_without_office_image(monkeypatch):
    monkeypatch.setattr(settings, "executor_office_image", "")

    with SessionLocal() as db:
        assert set(ensure_builtin_skills(db)) == {
            "bug-triage",
            "git",
            "implementation-planning",
            "office-documents",
            "document-authoring",
            "deck-authoring",
            "mindmap-authoring",
            "market-research",
            "chart-authoring",
            "regression-testing",
            "skill-manager",
            "architecture",
            "code-review",
            "debug",
            "deploy-checklist",
            "documentation",
            "fastmcp",
            "incident-response",
            "standup",
            "system-design",
            "tech-debt",
            "testing-strategy",
            "accessibility-review",
            "design-critique",
            "design-system",
            "ux-copy",
        }
        ensure_office_exec_tool(db)
        db.commit()
        assert all(not skill.enabled for skill in db.scalars(select(Skill)))
        assert db.scalars(select(ToolDefinition)).all() == []


def test_office_skill_is_discovered_without_image(monkeypatch):
    monkeypatch.setattr(settings, "executor_office_image", "")

    names = [item.name for item in discover_builtin_skills()]
    assert "office-documents" in names


# ---------------------------------------------------------------------------
# 播种
# ---------------------------------------------------------------------------


def test_office_skill_and_tool_are_seeded_when_image_configured(office_enabled):
    with SessionLocal() as db:
        seeded = ensure_builtin_skills(db)
        ensure_office_exec_tool(db)
        db.commit()

        assert "office-documents" in seeded

        skill = db.scalar(select(Skill).where(Skill.name == "office-documents"))
        assert skill is not None
        # 默认停用：它依赖执行器具备 Office 能力，由管理员显式启用。
        assert skill.enabled is False
        assert skill.package_source == "builtin:office-documents"
        assert "office.exec" in skill.instructions

        tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == OFFICE_EXEC_TOOL_NAME))
        assert tool is not None
        assert tool.execution_type == "executor"
        assert tool.read_only is False
        assert tool.config["image"] == office_enabled
        assert tool.config["runtime"] == "shell"
        assert tool.config["inputs"] == [
            {"argument": "docx_id", "target": "input/document.docx", "required": False},
            {"argument": "xlsx_id", "target": "input/workbook.xlsx", "required": False},
            {"argument": "pptx_id", "target": "input/deck.pptx", "required": False},
            {"argument": "png_id", "target": "input/chart.png", "required": False},
            {
                "argument": "docx_template",
                "target": "input/document-template.docx",
                "required": False,
                "source": "skill",
            },
            {
                "argument": "pptx_template",
                "target": "input/deck-template.pptx",
                "required": False,
                "source": "skill",
            },
        ]
        # 命令只能来自模型参数：config 里不允许出现命令字段。
        assert "command" not in tool.config
        assert "command" in tool.input_schema["required"]


def test_seeding_is_idempotent_and_keeps_user_edits(office_enabled):
    with SessionLocal() as db:
        ensure_builtin_skills(db)
        db.commit()

        skill = db.scalar(select(Skill).where(Skill.name == "office-documents"))
        skill.instructions = "我自己改过的正文"
        skill.enabled = True
        db.commit()

        assert ensure_builtin_skills(db) == []
        db.commit()

        again = db.scalar(select(Skill).where(Skill.name == "office-documents"))
        assert again.instructions == "我自己改过的正文"
        assert again.enabled is True
        # 没有多出一行
        assert len(db.scalars(select(Skill).where(Skill.name == "office-documents")).all()) == 1


def test_disabled_office_tool_is_not_recreated(office_enabled):
    """管理员显式停用后，内建播种不该把它偷偷建回来。"""
    with SessionLocal() as db:
        ensure_office_exec_tool(db)
        db.commit()

        tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == OFFICE_EXEC_TOOL_NAME))
        tool.enabled = False
        db.commit()

        ensure_office_exec_tool(db)
        db.commit()

        again = db.scalar(select(ToolDefinition).where(ToolDefinition.name == OFFICE_EXEC_TOOL_NAME))
        assert again.enabled is False


def test_new_tenant_gets_the_office_capability(office_enabled, client):
    response = client.post("/api/v1/tenants", json={"id": "acme", "name": "Acme"})
    assert response.status_code == 201, response.text

    token = set_tenant("acme")
    try:
        with SessionLocal() as db:
            skill = db.scalar(select(Skill).where(Skill.name == "office-documents"))
            tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == OFFICE_EXEC_TOOL_NAME))
            assert skill is not None
            assert skill.tenant_id == "acme"
            assert tool is not None
            assert tool.tenant_id == "acme"
    finally:
        reset_tenant(token)


def test_cross_tenant_seeding_lands_in_the_target_tenant(office_enabled):
    """给别的租户播种时，行必须落在那个租户，不能落在当前上下文。"""
    with SessionLocal() as db:
        ensure_builtin_capabilities(db, "acme")
        db.commit()

    token = set_tenant("acme")
    try:
        with SessionLocal() as db:
            skill = db.scalar(select(Skill).where(Skill.name == "office-documents"))
            assert skill is not None
            assert skill.tenant_id == "acme"
    finally:
        reset_tenant(token)

    # 当前租户（default）没有被顺手写脏
    with SessionLocal() as db:
        assert db.scalar(select(Skill).where(Skill.name == "office-documents")) is None


# ---------------------------------------------------------------------------
# 契约：预览脚本路径三处必须一致
# ---------------------------------------------------------------------------


def test_skill_markdown_declares_the_expected_name():
    create = parse_skill_markdown((SKILL_DIR / "SKILL.md").read_text(encoding="utf-8"))
    assert create.name == "office-documents"
    assert create.description


def test_render_script_path_is_consistent_across_skill_dockerfile_and_code():
    skill_text = render_skill_paths((SKILL_DIR / "SKILL.md").read_text(encoding="utf-8"))
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert OFFICE_RENDER_SCRIPT in skill_text
    assert OFFICE_RENDER_SCRIPT in dockerfile
    # 脚本本体就是镜像里那一份
    assert "builtin_skills/office-documents/scripts/render.py" in dockerfile


def test_skill_text_does_not_leak_octop_paths():
    """移植过来的是内容，不是对方的内部路径与占位符。"""
    skill_text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "{{OCTOP" not in skill_text
    assert "Octop" not in skill_text


# ---------------------------------------------------------------------------
# 任务型技能（写文档 / 做 PPT）
# ---------------------------------------------------------------------------

TASK_SKILLS = ("document-authoring", "deck-authoring", "market-research", "chart-authoring")


def test_task_skills_are_seeded_disabled_and_gated_on_office_image(monkeypatch):
    """两份任务技能与 office-documents 同门控：没有镜像就不该被启用。"""
    monkeypatch.setattr(settings, "executor_office_image", "")

    for name in TASK_SKILLS:
        assert BUILTIN_REQUIREMENTS[name] == "executor_office_image"
        assert builtin_requirement_met(name) is False

    with SessionLocal() as db:
        seeded = ensure_builtin_skills(db)
        db.commit()
        for name in TASK_SKILLS:
            assert name in seeded
            skill = db.scalar(select(Skill).where(Skill.name == name))
            assert skill is not None
            assert skill.enabled is False
            assert skill.package_source == f"builtin:{name}"


def test_task_skill_texts_stay_within_their_layer(monkeypatch):
    """平台契约（模板路径、校验纪律）写进技能正文；工具细节留在 office-documents。"""
    document = render_skill_paths((SKILLS_ROOT / "document-authoring" / "SKILL.md").read_text(encoding="utf-8"))
    deck = render_skill_paths((SKILLS_ROOT / "deck-authoring" / "SKILL.md").read_text(encoding="utf-8"))

    # 都引用同一个模板根与同一个渲染脚本（否则模型会自己编路径）
    for text in (document, deck):
        assert OFFICE_TEMPLATES_ROOT in text
        assert OFFICE_RENDER_SCRIPT in text
        # 诚实性：没回灌到图片就不许声称看过版面
        assert "目视" in text

    # 文档任务的分次续写契约：只追加、要挂载
    assert "docx_id" in document
    assert "只追加" in document
    # PPT 任务的版式纪律：只用模板版式，禁止绝对坐标摆正文
    assert "add_textbox" in deck
    assert "slide_layouts" in deck


def test_task_skill_names_are_declared_in_frontmatter():
    for name in TASK_SKILLS:
        create = parse_skill_markdown((SKILLS_ROOT / name / "SKILL.md").read_text(encoding="utf-8"))
        assert create.name == name
        assert create.description


# ---------------------------------------------------------------------------
# 渲染脚本本身
# ---------------------------------------------------------------------------


def test_render_rejects_non_office_files(tmp_path):
    module = _load_render_module()
    source = tmp_path / "notes.txt"
    source.write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError):
        module.render(source, tmp_path / "pages")


def test_render_refuses_to_overwrite_an_existing_preview_dir(tmp_path):
    module = _load_render_module()
    source = tmp_path / "report.docx"
    source.write_bytes(b"not really a docx")
    destination = tmp_path / "pages"
    destination.mkdir()

    with pytest.raises(FileExistsError):
        module.render(source, destination)


def test_check_reports_missing_renderers(monkeypatch, capsys):
    module = _load_render_module()

    def _no_soffice():
        raise OSError("LibreOffice is required to render Office documents.")

    monkeypatch.setattr(module, "libreoffice_command", _no_soffice)
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)

    assert module.check() == 1
    output = capsys.readouterr().out
    assert "preview unavailable" in output
    assert "LibreOffice" in output
    assert "Poppler" in output


def test_check_reports_ready_when_renderers_exist(monkeypatch, capsys):
    module = _load_render_module()

    monkeypatch.setattr(module, "libreoffice_command", lambda: "/usr/bin/soffice")
    monkeypatch.setattr(module.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert module.check() == 0
    assert "preview available" in capsys.readouterr().out
