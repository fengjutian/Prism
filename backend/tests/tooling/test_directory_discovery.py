from types import SimpleNamespace

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent, PolicyRule, ToolDefinition
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.governance.policy import PolicyEngine
from app.services.tooling.workspace.local_directory import local_directory_grant_key

RECOVERED = {
    "git.commit",
    "git.diff",
    "git.log",
    "git.show",
    "git.stage",
    "git.status",
    "git.unstage",
    "local_directory.download",
    "local_directory.read_document",
    "local_directory.read_many",
    "workspace.check_accessibility",
    "workspace.check_links",
    "workspace.check_responsive",
    "workspace.compare_interaction",
    "workspace.export_zip",
    "workspace.preview.bundle",
    "workspace.preview.diagnose",
    "workspace.preview_freshness",
    "workspace.preview_refresh",
    "workspace.trace_style",
    "workspace.verify_links",
}
WRITES = {"git.stage", "git.unstage", "git.commit", "workspace.export_zip", "local_directory.download"}


def test_directory_discovery_matches_policy_and_revocation(agent, tmp_path, monkeypatch):
    config = tmp_path / "grant.txt"
    config.write_text(str(tmp_path), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    with SessionLocal() as db:
        row = db.get(Agent, agent["id"])
        row.directory_guard_enabled = True
        row.local_directory_access = "edit"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        row.tool_names = sorted(RECOVERED)
        for name in RECOVERED:
            if not db.query(ToolDefinition).filter_by(name=name).first():
                db.add(
                    ToolDefinition(
                        name=name,
                        execution_type="builtin",
                        read_only=name not in WRITES,
                        enabled=True,
                        description=name,
                        input_schema={"type": "object"},
                    )
                )
            db.add(PolicyRule(agent_id=row.id, tool_name=name, effect="allow", priority=100))

        def offered():
            db.flush()
            return {s["function"]["name"] for s in available_tool_specs(db, agent=row)}

        assert offered() == RECOVERED
        row.local_directory_access = "read"
        assert offered() == RECOVERED - WRITES
        db.add(PolicyRule(agent_id=row.id, tool_name="git.status", effect="deny", priority=101))
        assert "git.status" not in offered()
        row.local_directory_grant_key = "expired"
        assert not offered()
        engine = PolicyEngine(db)
        assert not engine.tool_has_directory_isolation(
            SimpleNamespace(name="local_directory.read_many", execution_type="http")
        )
        assert not engine.tool_has_directory_isolation(
            SimpleNamespace(name="local_directory.unknown", execution_type="builtin")
        )
