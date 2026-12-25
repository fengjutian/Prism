import json
from pathlib import Path

from sqlalchemy import select

from prism_tools import ToolRegistry

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.skills_catalog.builtin_skills import ensure_builtin_capabilities
from app.services.tooling.core.categories import tool_classification


def test_dump_host_tools(client, tmp_path, monkeypatch):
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
    catalog = {tool.name for tool in ToolRegistry().list()}
    with SessionLocal() as db:
        rows = db.execute(select(ToolDefinition, tool_classification())).all()
    extra = []
    for tool, category in rows:
        if tool.name in catalog:
            continue
        schema = tool.input_schema or {}
        extra.append(
            {
                "name": tool.name,
                "description": tool.description,
                "category": category,
                "read_only": tool.read_only,
                "requires_approval": tool.requires_approval,
                "execution_type": tool.execution_type,
                "arguments": list((schema.get("properties") or {}).keys()),
            }
        )
    Path("..", ".tmp-verify", "host_tools.json").write_text(
        json.dumps(sorted(extra, key=lambda item: item["name"]), ensure_ascii=False, indent=2),
        encoding="utf8",
    )
    print("\nEXTRA", len(extra))
