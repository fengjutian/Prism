import io
import json
import zipfile
from importlib.util import find_spec

import pytest

from app.core.config import settings
from app.services.tooling.office.local import local_files
from app.services.tooling.workspace.local_directory import local_directory_grant_key
from app.workflows.quality_templates import QUALITY_TEMPLATES


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "site"
    root.mkdir()
    cfg = tmp_path / "cfg"
    cfg.write_text(str(root), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(cfg))
    monkeypatch.setattr(settings, "browser_enabled", True)
    return root, local_directory_grant_key("check")


def test_workflow_files(project):
    root, grant = project
    for template in QUALITY_TEMPLATES:
        (root / "input.json").write_text(json.dumps(template["spec"]))
        args = {"path": "input.json"}
        assert local_files.process("workflow.validate", args, grant)["valid"]
        assert local_files.process("workflow.requirements", args, grant)["tools"]
        assert local_files.process("workflow.plan", args, grant)["layers"]
        assert "issues" in local_files.process("workflow.lint", args, grant)
        ext, data = local_files.process("workflow.normalize", args, grant)
        assert ext == "json"
        (root / "normalized.json").write_bytes(data)
        diff = local_files.process("workflow.diff", {"paths": ["input.json", "normalized.json"]}, grant)
        assert not any(diff.values())
    (root / "input.json").write_text('{"nodes":[]}')
    assert not local_files.process("workflow.validate", args, grant)["valid"]


@pytest.mark.skipif(find_spec("playwright") is None, reason="Requires Playwright")
def test_site_review(project):
    root, grant = project
    for path, px in [("a.html", 0), ("b.html", 22)]:
        (root / path).write_text(
            f'<style>#a{{margin-left:{px}px}}</style><h1 id="a">Hello</h1><script>document.body.remove()</script>'
        )

    def call(name, **args):
        return local_files.process("site." + name, args, grant)

    view = {"width": 390, "height": 844}
    args = {"path": "a.html", "viewport": view}
    pair = {"reference": "a.html", "candidate": "b.html"}
    assert call("assets", path="a.html")
    assert call("layout", **args)["items"]
    assert b":root" in call("design_tokens", **args)[1]
    (root / "a.png").write_bytes(call("snapshot", **args)[1])
    assert call("visual_diff", reference="a.png", candidate="a.html", viewport=view)["pixels"]["ratio"] == 0
    assert call("layout_diff", **pair, viewport=view)["max_shift"] == 22
    assert call("diff_image", **pair, viewport=view)[0] == "png"
    assert not call("regression", **pair)["passed"]
    plan = call("repair_plan", **pair)
    assert plan["tasks"][0]["fixes"]["align"][0]["adjust_xywh"][0] == -22
    repaired = call("repair_verify", reference="a.html", before="b.html", candidate="a.html")
    assert repaired["passed"] and all("shift" in row["improved"] for row in repaired["views"])
    worse = call("repair_verify", **pair, before="a.html", max_shift=40, max_ratio=1)
    assert worse["meets_thresholds"] and not worse["passed"]
    assert call("seo_check", path="a.html")["checks"]["missing_title"]
    assert call("accessibility", path="a.html")["checks"]["missing_language"]
    (root / "ready.html").write_text(
        '<html lang="en"><title>Hello</title><meta name="description" content="hello">'
        '<meta name="viewport" content="width=device-width"><h1>Hello</h1></html>'
    )
    assert call("delivery_check", path="ready.html")["passed"]
    with zipfile.ZipFile(io.BytesIO(call("report", **pair)[1])) as report:
        assert len(report.namelist()) == 11
        assert len(json.loads(report.read("report.json"))["views"]) == 3
    (root / "b.html").write_text('<img src="https://example.invalid/a.png"><div style="width:2000px">x</div>')
    assert not call("responsive", path="b.html")["passed"]
