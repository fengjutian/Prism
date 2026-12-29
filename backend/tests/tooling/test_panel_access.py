from app.db.session import SessionLocal
from app.models.entities import PolicyRule
from app.services.governance.policy import PolicyEngine
from app.services.tooling import metadata, quality_catalog
from app.services.tooling.core import search
from app.services.tooling.office.advanced import advanced_catalog
from app.services.tooling.office.pro import pro_catalog
from app.services.tooling.workspace import project_shell


def test_center_metadata(client, agent, monkeypatch):
    with SessionLocal() as db:
        project_shell.register(db)
        db.commit()
    monkeypatch.setattr("app.api.v1.tools.invoke.shutil.which", lambda name: None)
    items = []
    while True:
        page = client.get(f"/api/v1/agents/{agent['id']}/tools?limit=200&offset={len(items)}").json()
        items.extend(page["items"])
        if not page["items"] or len(items) >= page["total"]:
            break
    rows = {item["name"]: item for item in items}
    for name, row in rows.items():
        if row["execution_type"] == "builtin":
            assert name in search._INTENTS
        if name in metadata.HOST_TOOLS:
            assert row["category"] == metadata.HOST_TOOLS[name][3]
    for name, (description, _, read_only) in quality_catalog.TOOLS.items():
        category, kit = (
            ("browser", "websiteReview") if name.startswith("site.") else ("automation", "workflowReview")
        )
        assert rows[name]["category"] == category
        assert rows[name]["access_kit"] == kit
        assert rows[name]["access_kit_size"] == sum(row["access_kit"] == kit for row in items)
        assert rows[name]["read_only"] == read_only
        assert description in search._INTENTS[name]
    groups = {
        "file": "workspace",
        "diagram": "drawing",
        "visio": "drawing",
        "mail": "communication",
        "calendar": "communication",
        "audio": "media",
        "image": "media",
        "video": "media",
    }
    for catalog, tier in [(pro_catalog, "Pro"), (advanced_catalog, "Plus")]:
        for name, (description, _, read_only) in catalog.TOOLS.items():
            prefix = name.split(".")[0]
            kit = prefix + tier
            assert rows[name]["category"] == groups.get(prefix, "office")
            assert rows[name]["access_kit"] == kit
            assert rows[name]["access_kit_size"] == sum(row["access_kit"] == kit for row in items)
            assert rows[name]["read_only"] == read_only
            assert search._INTENTS[name] == (description, name.replace(".", " ").replace("_", " "))

    for name, family in metadata.FAMILY_BY_NAME.items():
        assert name in search._INTENTS
        if name in rows and rows[name]["execution_type"] == "builtin":
            assert rows[name]["access_kit"] == family.kit
            assert rows[name]["category"] == family.category
            assert rows[name]["access_kit_size"] == metadata.KIT_SIZES[family.kit]
            assert rows[name]["access_kits"] == metadata.ACCESS_KITS[name]
    assert rows["shell.environment"]["access_kits"] == {
        "development": 21,
        "checks": 14,
        "python": 16,
        "rust": 16,
        "go": 12,
        "java": 13,
    }
    assert metadata.ACCESS_KITS["local_directory.edit"] == {"files": 15, "website": 39}
    assert metadata.ACCESS_KITS["shell.task.cancel"] == {"development": 21, "checks": 14}
    assert metadata.ACCESS_KITS["git.status"] == {"git": 12}
    assert metadata.ACCESS_KITS["database.query"] == {"sqlite": 9}
    assert metadata.ACCESS_KITS["workspace.export_zip"] == {"website": 39}
    assert metadata.ACCESS_KITS["shell.gradle.build"] == {"java": 13}
    assert "git.commit" not in metadata.ACCESS_KITS
    for name, kit in {
        "browser.tabs": "pageAudit",
        "browser.web_colors": "designAudit",
        "api.mock_start": "apiLab",
        "api.summary": "contractReview",
        "desktop.window_info": "nativeWindow",
        "desktop.changed_region": "uiReview",
        "shell.log_tail": "buildReports",
        "git.current": "gitReview",
        "code.imports": "sourceReview",
        "database.views": "sqliteReview",
        "zip.to_tar": "tar",
        "zip.extract": "zip",
        "gzip.verify": "tar",
        "video.info": "video",
        "data.merge": "tables",
        "file.compare": "fileChecks",
    }.items():
        assert metadata.FAMILY_BY_NAME[name].kit == kit
    assert "unzip" in search._INTENTS["zip.extract"]
    assert "encrypted zip create" in search._INTENTS["zip_aes.create"]
    assert "shell.exec" not in metadata.FAMILY_BY_NAME
    assert rows["video.info"]["access_kit"] == "video"
    assert rows["video.info"]["read_only"]
    assert rows["video.info"]["category"] == "media"
    assert rows["zip.list"]["category"] == "archives"
    registered = client.get("/api/v1/tools?category=archives&limit=200").json()["items"]
    assert "zip.list" in {item["name"] for item in registered}
    assert all(rows[item["name"]]["category"] == "archives" for item in registered)
    assert rows["video.info"]["missing_dependencies"] == ["ffprobe"]
    assert rows["video.trim"]["missing_dependencies"] == ["ffprobe", "ffmpeg"]
    assert not rows["video.trim"]["read_only"]
    assert rows["shell.go.build"]["requires_approval"]


def test_panel_rules_are_reversible_and_agent_specific(client, agent, echo_tool):
    aid = agent["id"]
    url = f"/api/v1/agents/{aid}/tool-access"
    for effect in ["allow", "deny", "allow"]:
        change = {"effect": effect, "tools": ["echo", "echo", "*", "missing"]}
        assert client.put(url, json=change).json() == ["echo"]
        assert client.put(url, json=change).json() == []
        with SessionLocal() as db:
            assert PolicyEngine(db).evaluate(agent_id=aid, tool_name="echo").effect == effect
            assert db.query(PolicyRule).filter_by(agent_id=aid, enabled=True).count() == 1


def test_panel_never_overwrites_independent_denial(client, agent, echo_tool):
    aid = agent["id"]
    client.post("/api/v1/policy-rules", json={"agent_id": aid, "effect": "deny", "tool_name": "echo"})
    response = client.put(f"/api/v1/agents/{aid}/tool-access", json={"effect": "allow", "tools": ["echo"]})
    assert response.json() == []
    with SessionLocal() as db:
        assert not PolicyEngine(db).evaluate(agent_id=aid, tool_name="echo").allowed
        assert not db.query(PolicyRule).filter_by(agent_id=aid, effect="allow").count()
