import asyncio
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from PIL import Image

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.services.tooling.preview.bundle import bundle
from app.services.tooling.preview.checks import inspect_preview
from app.services.tooling.preview.styles import check_responsive, trace_style
from app.services.tooling.preview.validation import (
    check_accessibility,
    compare_interaction,
    compare_layout,
    verify_links,
)
from app.services.tooling.workspace import actions as actions
from app.services.tooling.workspace.local_directory import ensure_local_directory_tool, local_directory_grant_key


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


def test_refresh_preserves_url_and_previous_good_snapshot(project, monkeypatch):
    root, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: key == grant)
    url = actions.preview(actions.START, {"entry": "index.html"}, "a", grant)["url"]
    try:
        original = urlopen(url).read()
        (root / "index.html").write_text('<script src="new.js"></script>')
        with pytest.raises(AppError):
            actions.preview(actions.REFRESH, {}, "a", grant)
        assert urlopen(url).read() == original
        (root / "new.js").write_text("void 0")
        assert actions.preview(actions.REFRESH, {}, "a", grant)["url"] == url
        assert urlopen(url.replace("index.html", "new.js")).read() == b"void 0"
    finally:
        actions.preview(actions.STOP, {}, "a", grant)


def test_accessibility_keyboard_and_names(project, monkeypatch):
    root, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: key == grant)
    (root / "index.html").write_text(
        '<button id="open" onclick="drawer.showModal()">Open</button><button></button>'
        '<dialog id="drawer"><input autofocus><button>OK</button></dialog>'
    )
    url = actions.preview(actions.START, {"entry": "index.html"}, "a", grant)["url"]
    try:
        report, _ = inspect_preview(
            url, inspection=check_accessibility, arguments={"opener": "#open", "dialog": "#drawer"}
        )
        assert report["unnamed_button_count"] == 1 and report["tab_order_sample"]
        assert report["dialog"] == {
            "opened": True,
            "tab_inside": True,
            "escape_closed": True,
            "focus_returned": True,
        }
    finally:
        actions.preview(actions.STOP, {}, "a", grant)


def test_snapshot_freshness(project, monkeypatch):
    root, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: key == grant)
    actions.preview(actions.START, {"entry": "index.html"}, "a", grant)
    try:
        assert actions.preview(actions.FRESHNESS, {}, "a", grant)["fresh"]
        (root / "index.html").write_text('<script src="new.js"></script>')
        (root / "new.js").write_text("void 0")
        (root / "style.css").unlink()
        report = actions.preview(actions.FRESHNESS, {}, "a", grant)
        assert not report["fresh"]
        assert report["modified"] == ["index.html"]
        assert report["deleted"] == ["style.css"]
        assert report["dependencies_outside_snapshot"] == ["new.js"]
        assert not actions.preview(actions.FRESHNESS, {}, "a", "old")["running"]
    finally:
        actions.preview(actions.STOP, {}, "a", grant)


def test_style_winners_and_responsive_overflow(project, monkeypatch):
    root, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: key == grant)
    (root / "index.html").write_text(
        '<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="home.css"><input id="q">'
    )
    (root / "base.css").write_text("#q {width:300px}")
    (root / "home.css").write_text("#q {width:480px}\n@media(max-width:600px){\n#q {width:440px}\n}")
    started = actions.preview(actions.START, {"entry": "index.html"}, "a", grant)
    try:
        for width, line, expected in [(1440, 1, "480px"), (390, 3, "440px")]:
            result, _ = inspect_preview(
                started["url"],
                inspection=trace_style,
                arguments={"selector": "#q", "property": "width", "width": width},
            )
            assert result["computed"] == expected
            winner = result["winning_declaration"]
            assert winner["source"].endswith("/home.css") and winner["line"] == line
        result, images = inspect_preview(started["url"], inspection=check_responsive)
        assert result["viewports"][0]["overflow_px"] > 0
        assert result["viewports"][-1]["overflow_px"] == 0
        assert len(images) == 3 and all(image.startswith(b"\x89PNG") for image in images)
    finally:
        actions.preview(actions.STOP, {}, "a", grant)


def test_preview_bundle_recursive_and_missing(project):
    root, grant = project
    (root / "style.css").write_text("@import 'more.css'; body{background:url(/missing.png)}")
    (root / "more.css").write_text("@import 'style.css';")
    result = bundle("index.html", grant)
    assert result["files"] == ["index.html", "style.css", "more.css"]
    assert result["missing_or_unreadable"] == ["missing.png"]


def test_layout_difference_and_link_targets(project, monkeypatch):
    root, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: key == grant)
    (root / "index.html").write_text(
        '<div id="q" style="width:80px">Q</div><a href="#q">OK</a>'
        '<a href="#missing">missing</a><img src="absent.png"><a href="https://example.org">external</a>'
    )
    url = actions.preview(actions.START, {"entry": "index.html"}, "a", grant)["url"]
    try:
        report, _ = inspect_preview(
            url,
            inspection=compare_layout,
            arguments={
                "selector": "#q",
                "reference": {
                    "x": 8,
                    "y": 8,
                    "width": 104,
                    "height": 20,
                    "viewport": {"width": 800, "height": 600},
                    "styles": {"fontSize": "20px"},
                },
            },
        )
        assert report["delta_px"]["width"] == -24
        assert report["style_changes"]["fontSize"]["actual"] == "16px"
        report, _ = inspect_preview(url, inspection=verify_links, arguments={"entry_url": url})
        assert report["checked"] == 3
        assert {row["target"] for row in report["failures"]} == {
            url + "#missing",
            url.replace("index.html", "absent.png"),
        }
    finally:
        actions.preview(actions.STOP, {}, "a", grant)


def test_render_diagnostics_and_steps(project, monkeypatch):
    root, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: key == grant)
    (root / "index.html").write_text(
        '<input id="name"><button onclick="document.querySelector(\'output\').hidden=false">OK</button>'
        '<output hidden>done</output><script src="missing.js"></script><script>throw Error("sample")</script>'
    )
    started = actions.preview(actions.START, {"entry": "index.html"}, "a", grant)
    try:
        report, png = inspect_preview(
            started["url"],
            [
                {"action": "fill", "selector": "#name", "value": "Ada"},
                {"action": "click", "selector": "button"},
                {"action": "visible", "selector": "output"},
                {"action": "visible", "selector": "#absent"},
            ],
        )
        assert report["entry_http_status"] == 200
        assert any(
            row.get("status") == 404 and row["url"].endswith("/missing.js") for row in report["failed_requests"]
        )
        assert "sample" in report["page_errors"]
        assert report["visible_elements"] >= 3
        assert [s["passed"] for s in report["steps"]] == [True, True, True, False]
        assert png.startswith(b"\x89PNG")
    finally:
        actions.preview(actions.STOP, {}, "a", grant)


def test_preview_gateway_and_revocation(project, client, agent):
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


def test_compare_interaction_drawer(project, monkeypatch):
    root, grant = project
    monkeypatch.setattr(actions, "preview_authorized", lambda owner, key: key == grant)
    (root / "index.html").write_text(
        '<button id="open" onclick="drawer.showModal()">Open</button>'
        '<dialog id="drawer"><input autofocus></dialog>'
    )
    url = actions.preview(actions.START, {"entry": "index.html"}, "a", grant)["url"]
    steps = [
        {"action": "observe", "selector": "dialog", "state": "hidden"},
        {"action": "click", "target": "#open", "selector": "input", "state": "focused"},
        {"action": "escape", "selector": "dialog", "state": "hidden"},
        {"action": "observe", "selector": "#open", "state": "focused"},
        {"action": "observe", "selector": "dialog", "state": "visible"},
    ]
    try:
        report, _ = inspect_preview(url, inspection=compare_interaction, arguments={"steps": steps})
        assert [row["matched"] for row in report["steps"]] == [True, True, True, True, False]
        assert not report["matched"]
    finally:
        actions.preview(actions.STOP, {}, "a", grant)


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
    result = actions.compare({"before": "a", "after": "b"}, store, "i", "r")
    assert result["artifact_id"] == "diff" and result["changed_ratio"] == 1.0
    assert not result["within_tolerance"]


def test_visual_tolerance_and_motion_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(actions.settings, "screenshot_channel_tolerance", 8)
    monkeypatch.setattr(actions.settings, "screenshot_dynamic_limit", 0.1)
    monkeypatch.setattr(actions.settings, "screenshot_changed_limit", 0.01)
    store = SimpleNamespace(
        resolve_input=lambda key: tmp_path / key, persist=lambda **kw: [SimpleNamespace(id="diff")]
    )
    args = {"before": "a.png", "after": "b.png", "baseline_repeat": "c.png"}
    Image.new("RGB", (10, 10), "black").save(tmp_path / "a.png")
    after = Image.new("RGB", (10, 10), (8, 8, 8))
    after.paste("white", (0, 0, 10, 1))
    after.save(tmp_path / "b.png")
    repeated = Image.new("RGB", (10, 10), "black")
    repeated.paste("white", (0, 0, 10, 1))
    repeated.save(tmp_path / "c.png")
    result = actions.compare(args, store, "i", "r")
    assert result["changed_ratio"] == 1 and result["stable_changed_ratio"] == 0
    assert result["within_tolerance"] and result["dynamic_ratio"] == 0.1
    after.putpixel((5, 5), (9, 0, 0))
    after.save(tmp_path / "b.png")
    assert not actions.compare(args, store, "i", "r")["within_tolerance"]
    repeated.putpixel((5, 5), (255, 255, 255))
    repeated.save(tmp_path / "c.png")
    result = actions.compare(args, store, "i", "r")
    assert result["excessive_motion"] and not result["within_tolerance"]
