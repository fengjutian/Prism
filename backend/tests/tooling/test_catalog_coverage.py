from sqlalchemy import select

from prism_tools import ToolRegistry

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.skills_catalog.builtin_skills import ensure_builtin_capabilities


def test_catalog_covers_registered_builtins(client, tmp_path, monkeypatch):
    root = tmp_path / "sample"
    root.mkdir()
    config = tmp_path / "grant.txt"
    config.write_text(str(root), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(settings, "git_repository_roots", str(root))
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_eval_js_enabled", True)
    with SessionLocal() as db:
        ensure_builtin_capabilities(db)
        db.commit()
        registered = set(
            db.scalars(select(ToolDefinition.name).where(ToolDefinition.execution_type == "builtin"))
        )
    catalog = {tool.name for tool in ToolRegistry().list()}
    assert registered <= catalog
