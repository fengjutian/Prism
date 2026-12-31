"""Exercise the bundled plugin through the API and the Agent Git dispatcher."""

import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Skill
from app.services.tooling.builtin.git import run_git_tool

URL = "/api/v1/git/performance-audit"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-c", "commit.gpgsign=false", *args], cwd=root, text=True).strip()


@pytest.fixture
def repository(tmp_path, monkeypatch):
    root = tmp_path / "demo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "test")
    git(root, "config", "user.email", "test@example.org")
    (root / "app.py").write_text(
        "async def load():\n    time.sleep(2)\n    for i in ids:\n        db.get(i)\n        httpx.Client()\n"
        "    db.query(Item).all()\n    query.offset(5000)\n",
        encoding="utf8",
    )
    (root / "app.tsx").write_text(
        "import graph from 'mermaid';\nimport * as icons from 'lucide-react';\n"
        "for (const x of items) { await work(x) }\nconst element = <Ctx.Provider value={{a}}/>;\n"
        "fetch(url, {cache: 'no-store'})",
        encoding="utf8",
    )
    (root / "package.json").write_text('{"dependencies":{"react":"19"}}', encoding="utf8")
    (root / "credentials.py").write_text("db.query(Key).all()", encoding="utf8")
    (root / "bad.py").write_text("invalid syntax ^", encoding="utf8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "create")
    monkeypatch.setattr(settings, "git_repository_roots", str(root))
    return root


def test_audit_shared_and_versioned(client, repository, tmp_path):
    rev = git(repository, "rev-parse", "HEAD")
    (repository / "app.py").write_text("pass", encoding="utf8")
    response = client.get(URL, params={"repo": "demo"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["revision"] == rev
    assert data["evidence"] == "static"
    assert data["scanned"] == 3 and data["skipped"] == 1
    assert "React" in data["stack"]
    assert len(data["counts"]) == 9
    assert data["counts"]["payload"] == 1
    assert "credentials" not in response.text and "db.query" not in response.text
    assert next(f for f in data["findings"] if f["rule"] == "query_loop")["line"] == 4
    assert (
        run_git_tool("git.performance_audit", {"repo": "demo"}, directory_root=repository, directory_access="read")
        == data
    )
    with pytest.raises(AppError):
        run_git_tool("git.performance_audit", {"repo": "demo"}, directory_root=tmp_path / "elsewhere")
    git(repository, "commit", "-qam", "change")
    assert "queries" not in client.get(URL, params={"repo": "demo"}).json()["counts"]
    assert client.get(URL, params={"repo": "demo", "revision": rev}).json() == data


def test_audit_rejects_invalid_input(client, repository, monkeypatch):
    for rev in ("--help", "HEAD~1", "deadbee"):
        assert client.get(URL, params={"repo": "demo", "revision": rev}).status_code == 422
    assert client.get(URL, params={"repo": str(repository.parent)}).status_code in (403, 422)
    monkeypatch.setattr(settings, "git_repository_roots", "")
    assert client.get(URL, params={"repo": "demo"}).status_code == 422


def test_bundled_audit_app_and_skill(client, monkeypatch):
    monkeypatch.setattr(settings, "plugin_dir", str(Path(__file__).resolve().parents[2] / "plugins"))
    apps = client.get("/api/v1/tools/plugins/apps").json()
    app = next(x for x in apps if x["plugin"] == "performance_audit")
    asset = client.get("/api/v1" + app["entry_url"])
    assert asset.status_code == 200 and "export default function Dashboard" in asset.text
    response = client.post("/api/v1/tools/plugins/performance_audit/skills/import")
    assert response.status_code in (200, 201), response.text
    assert response.json()["imported"] == ["performance-audit"]
    path = Path(settings.plugin_dir) / "performance_audit/skills/performance-audit/SKILL.md"
    body = path.read_text(encoding="utf-8").split("\n---\n", 1)[1].strip()
    with SessionLocal() as db:
        instructions = db.scalar(select(Skill.instructions).where(Skill.name == "performance-audit"))
    assert instructions == body
    for number in "一二三四五六七":
        assert f"# 第{number}部分" in body
    assert "PERFORMANCE_AUDIT.md" in body and "PERFORMANCE_BASELINE.md" in body
    assert "# 最终执行原则" in body
