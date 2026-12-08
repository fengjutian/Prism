import asyncio
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from PIL import Image

from app.core.config import settings
from app.core.errors import AppError
from app.services.tooling import workspace_actions as actions
from app.services.tooling.local_directory import local_directory_grant_key


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "site"
    root.mkdir()
    config = tmp_path / "directory.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    (root / "index.html").write_text('<link href="style.css">', encoding="utf-8")
    (root / "style.css").write_bytes(b"a{}\nb{}\n")
    return root, local_directory_grant_key()


def test_preview_lifecycle(project, monkeypatch):
    _, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: owner == "a" and key == grant)
    result = actions.preview(
        actions.START, {"entry": "index.html", "files": ["index.html", "style.css"]}, "a", grant
    )
    try:
        assert actions.preview(actions.STATUS, {}, "a", grant)["http_status"] == 200
        assert not actions.preview(actions.STATUS, {}, "b", grant)["running"]
        assert urlopen(result["url"], timeout=2).read() == b'<link href="style.css">'
        assert urlopen(result["url"].replace("index.html", "style.css"), timeout=2).read().startswith(b"a{}")
        with pytest.raises(HTTPError):
            urlopen(result["url"].replace("index.html", "secret.txt"), timeout=2)
    finally:
        actions.preview(actions.STOP, {}, "a", grant)
    assert not actions.preview(actions.STATUS, {}, "a", grant)["running"]


def test_read_ranges_and_directory_boundary(project):
    _, grant = project
    read = actions.read_many({"files": [{"path": "style.css", "start_line": 2}]}, grant)
    assert read["files"][0]["text"] == "b{}\n"
    with pytest.raises(AppError):
        actions.snapshot(["../directory.txt"], grant)


def test_preview_gateway_and_revocation(project, client, agent):
    from app.db.session import SessionLocal
    from app.services.tooling.local_directory import ensure_local_directory_tool

    with SessionLocal() as db:
        ensure_local_directory_tool(db)
        db.commit()
    agent_url = f"/api/v1/agents/{agent['id']}"

    def invoke(name, arguments):
        return client.post(f"{agent_url}/tools/{name}/invoke", json={"arguments": arguments}).json()

    args = {"files": ["index.html"], "entry": "index.html"}
    assert invoke(actions.START, args)["status"] == "denied"
    assert client.patch(agent_url, json={"local_directory_access": "edit"}).is_success
    started = invoke(actions.START, args)
    assert started["status"] == "succeeded", started
    try:
        assert invoke(actions.STATUS, {})["result"]["http_status"] == 200
        assert client.patch(agent_url, json={"local_directory_access": "deny"}).is_success
        with pytest.raises(HTTPError) as error:
            urlopen(started["result"]["url"], timeout=2)
        assert error.value.code == 404
    finally:
        actions.preview(actions.STOP, {}, agent["id"], project[1])


def test_script_uses_offline_copy(project, monkeypatch):
    root, grant = project
    (root / "package.json").write_text('{"scripts":{"test":"node test.js"}}')

    async def run(self, **kwargs):
        assert kwargs["require_offline"]
        assert (kwargs["workspace_dir"] / "project/package.json").read_bytes() == (
            root / "package.json"
        ).read_bytes()
        assert kwargs["command"] == "cd /workspace/project && npm run test"
        return SimpleNamespace(status="succeeded", stdout="ok", stderr="", exit_code=0)

    monkeypatch.setattr(actions.ExecutorClient, "run", run)
    assert asyncio.run(actions.run_script({"script": "test", "files": ["package.json"]}, grant))["exit_code"] == 0


def test_diff_counts_changed_pixels(tmp_path):
    for name, color in [("a", "black"), ("b", "white")]:
        Image.new("RGB", (2, 2), color).save(tmp_path / (name + ".png"))

    def persist(**kwargs):
        assert Path(kwargs["artifacts"][0].source).is_file()
        return [SimpleNamespace(id="diff")]

    store = SimpleNamespace(resolve_input=lambda key: tmp_path / (key + ".png"), persist=persist)
    assert actions.compare({"before": "a", "after": "b"}, store, "i", "r") == {
        "artifact_id": "diff",
        "changed_ratio": 1.0,
    }
