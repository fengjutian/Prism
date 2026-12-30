import base64
import gzip
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import zipfile
from contextlib import closing
from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolInvocation
from app.services.agents.runtime import agent_runtime
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.artifacts.service import ArtifactStore
from app.services.git import inspect_refs
from app.services.governance import secrets
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.tooling import window_scope
from app.services.tooling.builtin.git import ensure_git_tools, run_git_tool
from app.services.tooling.office.local import local_catalog, local_files, secure_archive
from app.services.tooling.workspace import managed, project_shell, sqlite_tools
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.fixture
def root(tmp_path, monkeypatch, agent):
    base = tmp_path / "sample"
    base.mkdir()
    config = tmp_path / "grant.txt"
    config.write_text(str(base), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(settings, "git_repository_roots", str(base))
    with SessionLocal() as db:
        project_shell.register(db)
        ensure_git_tools(db)
        row = db.get(Agent, agent["id"])
        row.local_directory_access = "read"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        row.directory_guard_enabled = True
        db.commit()
    return base


def invoke(client, agent, name, **args):
    url = f"/api/v1/agents/{agent['id']}/tools/{name}/invoke"
    response = client.post(url, json={"arguments": args})
    assert response.status_code == 200, response.text
    return response.json()


def allow(client, agent, names):
    url = f"/api/v1/agents/{agent['id']}/tool-access"
    reply = client.put(url, json={"effect": "allow", "tools": list(names)})
    assert set(reply.json()) == set(names), reply.text
    with SessionLocal() as db:
        specs = available_tool_specs(db, agent=db.get(Agent, agent["id"]))
        assert set(names) <= {spec["function"]["name"] for spec in specs}


def test_api_lab_gateway(client, agent, root):
    examples = {
        "GET /users/{id} 200 application/json": {"items": [{"name": "Ada"}]},
        "GET /users/{id} 404 application/json": {"error": "not found"},
        "POST /users 201 application/json": {"created": True},
    }
    (root / "examples.json").write_text(json.dumps(examples))
    tests = [
        {
            "method": "GET",
            "route": "/users/7",
            "expected_status": 200,
            "pointer": "/items/0/name",
            "expected": "Ada",
        },
        {"method": "GET", "route": "/users/7", "response_status": 404, "expected_status": 404},
        {"method": "POST", "route": "/users", "body": {"name": "demo"}, "expected_status": 201},
        {"method": "GET", "route": "/missing", "expected_status": 404},
    ]
    (root / "cases.json").write_text(json.dumps(tests))
    doc = {
        "openapi": "3.0.3",
        "components": {"schemas": {"Name": {"type": "string"}}},
        "paths": {
            "/demo": {
                "get": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "example": 42,
                                    "schema": {"$ref": "#/components/schemas/Name"},
                                }
                            }
                        },
                        "404": {},
                    }
                }
            }
        },
    }
    (root / "api.json").write_text(json.dumps(doc))

    def run(op, **args):
        return invoke(client, agent, "api." + op, **args)

    assert not run("mock_start", path="examples.json")["allowed"]
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, local_catalog.api_examples.TOOLS)
    assert run("mock_routes", path="../unsafe.json")["status"] != "succeeded"
    assert len(run("mock_routes", path="examples.json")["result"]["routes"]) == 3
    assert run("example_check", path="api.json")["result"]["issues"][0]["issue"] == "type"
    assert run("example_gaps", path="api.json")["result"]["issues"][0]["status"] == "404"
    opened = run("mock_start", path="examples.json")
    assert opened["status"] == "succeeded", opened
    sid = opened["result"]["service_id"]
    try:
        assert run("mock_status")["result"]["running"]
        assert run("mock_start", path="examples.json")["status"] != "succeeded"
        assert run("request", service_id=sid, method="GET", route="/users/7")["result"]["body"] == {
            "items": [{"name": "Ada"}]
        }
        assert run("assert_response", service_id=sid, **tests[0])["result"]["passed"]
        assert run("request", service_id=sid, method="GET", route="http://example.test/")["status"] != "succeeded"
        report = run("test_suite", service_id=sid, cases="cases.json")["result"]
        assert (report["passed"], report["failed"]) == (3, 1)
        history = run("mock_history", service_id=sid)["result"]["requests"]
        assert len(history) == 6 and "Ada" not in json.dumps(history)
        for op, params in [("test_report", {"cases": "cases.json"}), ("test_template", {})]:
            result = run(op, path="examples.json", **params)
            assert result["status"] == "succeeded", result
            with SessionLocal() as db:
                value = json.loads(ArtifactStore(db).resolve_input(result["result"]["artifact_id"]).read_bytes())
            if op == "test_report":
                assert value["passed"] == 3
            else:
                assert len(value) == 3
    finally:
        assert not run("mock_stop", service_id=sid)["result"]["running"]
    assert not run("mock_status")["result"]["running"]
    assert run("request", service_id=sid, method="GET", route="/users/7")["status"] != "succeeded"
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "read"
        db.commit()
    assert not run("mock_start", path="examples.json")["allowed"]


@pytest.mark.skipif(find_spec("playwright") is None, reason="Requires Playwright")
def test_site_workflows(client, agent, root, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, ["site.assets", "site.regression", "site.report", "site.responsive"])
    (root / "a.html").write_text("<h1>Hello</h1>")
    (root / "b.html").write_text("<h1 style='margin-left:80px'>Hello</h1>")

    def execute(key, **args):
        created = client.post(f"/api/v1/workflow-templates/{key}/definitions")
        assert created.status_code == 201, created.text
        run = client.post(
            f"/api/v1/workflow-definitions/{created.json()['id']}/runs",
            json={"input": {"agent": agent["id"], **args}},
        )
        assert run.status_code == 202, run.text
        detail = client.get(f"/api/v1/workflow-executions/{run.json()['id']}").json()
        assert detail["status"] == "succeeded", detail
        return detail["node_outputs"]

    for candidate, passed in [("b.html", False), ("a.html", True)]:
        nodes = execute("site-regression", reference="a.html", candidate=candidate, max_ratio=0.01, max_shift=4)
        assert nodes["visual_check"]["result"]["passed"] is passed
        if not passed:
            with SessionLocal() as db:
                report = ArtifactStore(db).resolve_input(nodes["evidence"]["result"]["artifact_id"])
                assert zipfile.is_zipfile(report)
        else:
            assert "accepted" in nodes
    assert len(execute("site-batch", pages=["a.html", "b.html"])["responsive_pages"]["items"]) == 2


def test_quality_gateway(client, agent, root):
    path = "workflow.json"
    spec = {"name": "demo", "nodes": [{"id": "first", "kind": "noop"}]}
    (root / path).write_text(json.dumps(spec))
    assert not invoke(client, agent, "workflow.validate", path=path)["allowed"]
    allow(client, agent, ["workflow.validate", "workflow.requirements", "workflow.lint", "workflow.plan"])
    assert invoke(client, agent, "workflow.validate", path=path)["result"]["valid"]
    assert invoke(client, agent, "workflow.validate", path="../workflow.json")["status"] != "succeeded"
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, ["workflow.diagram"])
    result = invoke(client, agent, "workflow.diagram", path=path)["result"]
    with SessionLocal() as db:
        assert b"first" in ArtifactStore(db).resolve_input(result["artifact_id"]).read_bytes()
    response = client.post("/api/v1/workflow-templates/workflow-review/definitions")
    assert response.status_code == 201, response.text
    run = client.post(
        f"/api/v1/workflow-definitions/{response.json()['id']}/runs",
        json={"input": {"agent": agent["id"], "path": path}},
    )
    assert run.status_code == 202, run.text
    detail = client.get(f"/api/v1/workflow-executions/{run.json()['id']}").json()
    assert detail["status"] == "succeeded", detail
    assert "summary" in detail["node_outputs"]


def test_local_file_policy(client, agent, root):
    (root / "bad.pdf").write_bytes(b"bad")
    assert not invoke(client, agent, "pdf.info", path="bad.pdf")["allowed"]
    allow(client, agent, ["pdf.info"])
    for path in ("bad.pdf", "../outside.pdf"):
        assert invoke(client, agent, "pdf.info", path=path)["status"] != "succeeded"
    assert not invoke(client, agent, "word.create", title="Demo", text="body")["allowed"]
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, ["word.create", "word.read"])
    created = invoke(client, agent, "word.create", title="Demo", text="body")
    assert created["status"] == "succeeded", created
    with SessionLocal() as db:
        path = ArtifactStore(db).resolve_input(created["result"]["artifact_id"])
        (root / "demo.docx").write_bytes(path.read_bytes())
    direct = invoke(client, agent, "word.read", artifact_id=created["result"]["artifact_id"])
    assert direct["status"] == "succeeded", direct
    assert direct["result"]["paragraphs"] == ["Demo", "body"]
    assert invoke(client, agent, "word.read", path="demo.docx")["result"]["paragraphs"] == ["Demo", "body"]
    assert not invoke(client, agent, "word.create", title="x", text="x", output="demo.docx")["allowed"]
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "read"
        db.commit()
    assert not invoke(client, agent, "word.create", title="Demo", text="body")["allowed"]
    for name in local_catalog.TOOLS:
        assert not managed.workspace_tools(name, SimpleNamespace(), SimpleNamespace(), SimpleNamespace())


def test_zip_gateway(client, agent, root):
    def run(op, **args):
        return invoke(client, agent, "zip." + op, **args)

    def body(output):
        with SessionLocal() as db:
            return ArtifactStore(db).resolve_input(output["artifact_id"]).read_bytes()

    (root / "docs").mkdir()
    (root / "docs/说明.txt").write_text("内容", encoding="utf-8")
    (root / "extra.txt").write_bytes(b"extra")
    assert not run("list", path="demo.zip")["allowed"]
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, [name for name in local_catalog.TOOLS if name.startswith("zip.")])
    created = run("create", files=["docs/说明.txt"])
    assert created["status"] == "succeeded", created
    original = body(created["result"])
    (root / "demo.zip").write_bytes(original)
    assert run("verify", path="demo.zip")["result"] == {"ok": True, "files": 1}
    assert run("read_text", path="demo.zip", member="docs/说明.txt")["result"]["text"] == "内容"
    assert run("add", path="demo.zip", files=["docs/说明.txt"])["status"] != "succeeded"
    added = run("add", path="demo.zip", files=["extra.txt"])
    (root / "copy.zip").write_bytes(body(added["result"]))
    assert len(run("list", path="copy.zip")["result"]["items"]) == 2
    extracted = run("extract", path="copy.zip")
    assert extracted["status"] == "succeeded", extracted
    assert {i["filename"]: body(i) for i in extracted["result"]["items"]} == {
        "docs/说明.txt": "内容".encode(),
        "extra.txt": b"extra",
    }
    assert len(run("extract", path="copy.zip", members=["extra.txt"])["result"]["items"]) == 1
    removed = run("remove", path="copy.zip", members=["extra.txt"])
    with zipfile.ZipFile(io.BytesIO(body(removed["result"]))) as z:
        assert z.namelist() == ["docs/说明.txt"]
    assert (root / "demo.zip").read_bytes() == original
    for names in (["../bad"], ["/absolute"], ["C:/bad"], ["same", "SAME"], ["one", "one/two"]):
        with zipfile.ZipFile(root / "bad.zip", "w") as z:
            for n in names:
                z.writestr(n, b"x")
        assert run("extract", path="bad.zip")["status"] != "succeeded"
    with zipfile.ZipFile(root / "bad.zip", "w") as z:
        z.writestr("bad.txt", b"original")
    bad = root / "bad.zip"
    bad.write_bytes(bad.read_bytes().replace(b"original", b"modified"))
    assert run("verify", path="bad.zip")["status"] != "succeeded"
    assert run("create", files=["../outside"])["status"] != "succeeded"
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "read"
        db.commit()
    assert run("list", path="demo.zip")["allowed"]
    assert not run("extract", path="demo.zip")["allowed"]


def test_tar_gzip_gateway(client, agent, root):
    def run(name, **args):
        return invoke(client, agent, name, **args)

    def body(output):
        with SessionLocal() as db:
            return ArtifactStore(db).resolve_input(output["artifact_id"]).read_bytes()

    def result(name, **args):
        reply = run(name, **args)
        assert reply["status"] == "succeeded", reply
        return reply["result"]

    assert not run("tar.list", path="demo.tar")["allowed"]
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, [n for n in local_catalog.TOOLS if n.startswith(("tar.", "gzip.")) or n == "zip.to_tar"])
    (root / "docs").mkdir()
    (root / "docs/信息.txt").write_text("测试", encoding="utf8")
    (root / "two.bin").write_bytes(b"123")
    paths = ["docs/信息.txt", "two.bin"]
    data = body(result("tar.create", files=paths, compression="gzip"))
    (root / "sample.tgz").write_bytes(data)
    assert [x["name"] for x in result("tar.list", path="sample.tgz")["items"]] == paths
    assert result("tar.read_text", path="sample.tgz", member=paths[0])["text"] == "测试"
    selected = result("tar.extract", path="sample.tgz", members=["two.bin"])["items"]
    assert len(selected) == 1 and body(selected[0]) == b"123"
    (root / "copy.zip").write_bytes(body(result("tar.to_zip", path="sample.tgz")))
    (root / "again.tar").write_bytes(body(result("zip.to_tar", path="copy.zip", compression="none")))
    assert [body(i) for i in result("tar.extract", path="again.tar")["items"]] == ["测试".encode(), b"123"]
    packed = body(result("gzip.compress", path="two.bin"))
    (root / "two.bin.gz").write_bytes(packed)
    assert result("gzip.verify", path="two.bin.gz") == {"ok": True, "bytes": 3}
    assert body(result("gzip.decompress", path="two.bin.gz")) == b"123"
    for bad in (packed[:-1], packed + packed, gzip.compress(bytes(16 * 1024**2 + 1))):
        (root / "bad.gz").write_bytes(bad)
        assert run("gzip.verify", path="bad.gz")["status"] != "succeeded"
    for key, kind in [("../outside", tarfile.REGTYPE), ("link", tarfile.SYMTYPE), ("hard", tarfile.LNKTYPE)]:
        with tarfile.open(root / "bad.tar", "w") as archive:
            item = tarfile.TarInfo(key)
            item.type = kind
            archive.addfile(item)
        assert run("tar.extract", path="bad.tar")["status"] != "succeeded"
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "read"
        db.commit()
    assert result("tar.list", path="again.tar")["items"]
    assert not run("tar.extract", path="again.tar")["allowed"]


def test_archive_binary_missing(monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(AppError):
        secure_archive.binary()


@pytest.mark.parametrize("kind,ext", [("archive7z", "7z"), ("zip_aes", "zip")])
def test_protected_archive(client, agent, root, monkeypatch, kind, ext):
    try:
        secure_archive.binary()
    except AppError:
        pytest.skip("requires full 7-Zip")
    monkeypatch.setattr(settings, "secrets_key", base64.b64encode(b"k" * 32).decode())
    password = "fixture-secret-123" if kind == "zip_aes" else "测试密码-123"
    ref = "{{secret:ArchiveKey}}"
    with SessionLocal() as db:
        actor = db.get(Agent, agent["id"])
        actor.local_directory_access = "edit"
        secrets.upsert_secret(db, name="ArchiveKey", value=password)
        secrets.upsert_secret(db, name="UnicodeKey", value="测试密码-123")
        secrets.upsert_secret(db, name="WrongKey", value="not-correct")
        actor.secret_names = ["ArchiveKey", "WrongKey", "UnicodeKey"]
        db.commit()
    allow(client, agent, [n for n in local_catalog.ARCHIVES if n.startswith(kind + ".")])

    def run(op, **kwargs):
        result = invoke(client, agent, kind + "." + op, **kwargs)
        assert password not in str(result)
        return result

    (root / "docs").mkdir()
    member = "docs/测试.txt"
    (root / member).write_text("hello", encoding="utf-8")
    for bad in [password, "{{secret:Unauthorized}}"]:
        assert run("create", files=[member], password_ref=bad)["status"] != "succeeded"
    if kind == "zip_aes":
        assert run("create", files=[member])["status"] != "succeeded"
        assert run("create", files=[member], password_ref="{{secret:UnicodeKey}}")["status"] != "succeeded"
    else:
        plain = run("create", files=[member])
        assert plain["status"] == "succeeded"
        with SessionLocal() as db:
            (root / "plain.7z").write_bytes(
                ArtifactStore(db).resolve_input(plain["result"]["artifact_id"]).read_bytes()
            )
        assert run("verify", path="plain.7z")["result"]["ok"]
    result = run("create", files=[member], password_ref=ref)
    assert result["status"] == "succeeded", result
    path = "example." + ext
    with SessionLocal() as db:
        raw = ArtifactStore(db).resolve_input(result["result"]["artifact_id"]).read_bytes()
        (root / path).write_bytes(raw)
        calls = db.scalars(select(ToolInvocation).where(ToolInvocation.tool_name == kind + ".create")).all()
        assert calls and all(password not in str(c.arguments) for c in calls)
        assert any(ref in str(c.arguments) for c in calls)
    assert run("list", path=path, password_ref=ref)["result"]["items"][0]["encrypted"]
    assert run("verify", path=path, password_ref=ref)["result"]["ok"]
    assert run("verify", path=path, password_ref="{{secret:WrongKey}}")["status"] != "succeeded"
    assert run("extract", path=path)["status"] != "succeeded"
    assert run("read_text", path=path, password_ref=ref, member=member)["result"]["text"] == "hello"
    # 断言带上返回值：工具失败时 result 是 None，直接下标会抛
    # TypeError，把真正的错误信息（状态与错误码）吞掉。
    extracted_call = run("extract", path=path, password_ref=ref, members=[member])
    assert extracted_call["status"] == "succeeded", extracted_call
    extracted = extracted_call["result"]["items"]
    assert extracted[0]["filename"] == member
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).secret_names = []
        db.commit()
    assert run("extract", path=path, password_ref=ref)["status"] != "succeeded"


def test_data_center_tools(client, agent, root):
    (root / "a.csv").write_bytes(b"id,name\r\n001,=demo\r\n002,\r\n001,copy\r\n")
    (root / "b.csv").write_bytes((root / "a.csv").read_bytes())
    (root / "c.tsv").write_bytes(b"name\tid\nitem\t003\n")
    (root / "d.json").write_bytes(b'[{"id":12},{"id":3},{"id":true}]')
    names = local_catalog.DATA_TOOLS
    allow(client, agent, [n for n in names if n in local_catalog.READ])
    called = set()

    def run(name, **args):
        reply = invoke(client, agent, name, **args)
        assert reply["status"] == "succeeded", reply
        called.add(name)
        if name in local_catalog.READ:
            return reply["result"]
        with SessionLocal() as db:
            return ArtifactStore(db).resolve_input(reply["result"]["artifact_id"]).read_bytes()

    assert len(run("file.checksum", path="a.csv")["sha256"]) == 64
    assert run("file.compare", paths=["a.csv", "c.tsv"])["first_difference"] == 0
    assert run("file.duplicates", files=["a.csv", "b.csv", "c.tsv"])["groups"] == [["a.csv", "b.csv"]]
    assert run("data.inspect", path="a.csv")["empty"]["name"] == 1
    assert invoke(client, agent, "file.checksum", path="../outside")["status"] != "succeeded"
    assert not invoke(client, agent, "data.convert", path="a.csv", output="xlsx")["allowed"]
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, [n for n in names if n not in local_catalog.READ])
    book = load_workbook(io.BytesIO(run("data.convert", path="a.csv", output="xlsx")))
    assert book.active["A2"].value == "001" and book.active["B2"].data_type == "s"
    assert "'=demo" in run("data.convert", path="a.csv", output="csv").decode("utf-8-sig")
    merged = run("data.merge", paths=["a.csv", "c.tsv"], output="jsonl")
    assert json.loads(merged.splitlines()[-1]) == {"name": "item", "id": "003"}
    assert len(json.loads(run("data.deduplicate", path="a.csv", columns=["id"], output="json"))) == 2
    assert (
        run("data.select", path="a.csv", columns=["name", "id"], output="tsv")
        .decode("utf-8-sig")
        .startswith("name\tid")
    )
    assert json.loads(run("data.filter", path="d.json", field="id", value=1, output="json")) == []
    assert json.loads(run("data.sort", path="d.json", field="id", descending=True, output="json"))[0]["id"] == 12
    assert called == set(names)
    (root / "bad.jsonl").write_bytes(b'{"a":1,"a":2}\n')
    assert invoke(client, agent, "data.inspect", path="bad.jsonl")["status"] != "succeeded"
    assert invoke(client, agent, "data.merge", paths=["a.csv", "d.json"], output="csv")["status"] != "succeeded"
    assert (root / "a.csv").read_bytes() == (root / "b.csv").read_bytes()


class WindowProvider(ModelProvider):
    def __init__(self):
        self.replies = [
            ModelReply(
                text="",
                tool_calls=(ToolCall(id="bound", name="desktop.window_info", arguments={"binding": "test"}),),
            ),
            ModelReply(text="done"),
        ]

    async def generate(self, *, model, messages, tools=None):
        return self.replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def test_suite_gateway(client, agent, root, monkeypatch, conversation):
    (root / "sample.py").write_text("import os")
    (root / "spec.json").write_text('{"openapi":"3.0.0","paths":{}}')
    allow(client, agent, ["code.imports", "api.summary", "shell.log_tail", "desktop.scale_point"])
    assert invoke(client, agent, "code.imports", path="sample.py")["result"]["imports"][0]["module"] == "os"
    assert invoke(client, agent, "api.summary", path="spec.json")["result"]["paths"] == 0
    assert invoke(client, agent, "shell.log_tail", path="sample.py", lines=2)["result"]["lines"] == ["import os"]
    assert invoke(client, agent, "desktop.scale_point", x=2, y=6, dpi=144)["result"]["pixels"] == [3, 9]
    assert invoke(client, agent, "code.imports", path="../outside.py")["status"] != "succeeded"
    monkeypatch.delenv("PRISM_BOUND_WINDOW", raising=False)
    assert not window_scope.enabled(agent["id"])
    monkeypatch.setattr(window_scope, "enabled", lambda owner: owner == agent["id"])
    calls = []
    monkeypatch.setattr(window_scope, "execute", lambda *args: calls.append(args) or {"visible": True})
    allow(client, agent, ["desktop.window_info"])
    url = f"/api/v1/agents/{agent['id']}/tools/desktop.window_info/invoke"
    response = client.post(url, json={"arguments": {"binding": "test"}})
    assert response.status_code == 403, response.text
    provider = WindowProvider()
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "inspect bound window"}
    )
    assert response.status_code == 202, response.text
    assert not calls
    approved = client.post(f"/api/v1/approvals/{response.json()['approval_id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert calls == [(agent["id"], "desktop.window_info", {"binding": "test"})]
    assert client.post(f"/api/v1/approvals/{response.json()['approval_id']}/approve", json={}).status_code == 409
    assert len(calls) == 1


def test_pro_gateway(client, agent, root):
    (root / "a.txt").write_text("example")
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    names = ["file.snapshot", "file.sync_plan", "visio.create", "file.restore", "convert.text_epub"]
    allow(client, agent, names)
    created = invoke(client, agent, "file.snapshot", files=["a.txt"])
    assert created["status"] == "succeeded", created
    with SessionLocal() as db:
        data = ArtifactStore(db).resolve_input(created["result"]["artifact_id"]).read_bytes()
    (root / "base.zip").write_bytes(data)
    (root.parent / "outside.zip").write_bytes(data)
    (root / "a.txt").write_text("updated")
    assert invoke(client, agent, "file.restore", path="base.zip")["status"] == "succeeded"
    assert (root / "a.txt").read_text() == "updated"
    assert invoke(client, agent, "visio.create", steps=["one", "two"])["status"] == "succeeded"
    assert invoke(client, agent, "convert.text_epub", path="a.txt", title="Book")["status"] == "succeeded"
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "read"
        db.commit()
    assert not invoke(client, agent, "file.restore", path="base.zip")["allowed"]
    plan = invoke(client, agent, "file.sync_plan", files=["a.txt"], baseline="base.zip")
    assert plan["result"]["modified"] == ["a.txt"]
    denied = invoke(client, agent, "file.sync_plan", files=["a.txt"], baseline="../outside.zip")
    assert denied["status"] != "succeeded"


def test_advanced_gateway(client, agent, root):
    (root / "sample.txt").write_bytes(b"content")
    allow(client, agent, ["file.inventory"])
    assert invoke(client, agent, "file.inventory", files=["sample.txt"])["result"]["total_bytes"] == 7
    assert invoke(client, agent, "file.inventory", files=["../outside.txt"])["status"] != "succeeded"
    steps = ["start", "finish"]
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, ["diagram.flow", "mail.draft", "calendar.create", "file.classify"])
    for name, args in [
        ("diagram.flow", {"steps": steps}),
        ("mail.draft", {"recipient": "test@example.org", "subject": "Topic", "text": "Body"}),
        (
            "calendar.create",
            {"title": "Task", "start": "2026-01-01T10:00Z", "end": "2026-01-01T11:00Z", "location": "room"},
        ),
        ("file.classify", {"files": ["sample.txt"]}),
    ]:
        result = invoke(client, agent, name, **args)
        assert result["status"] == "succeeded", result
        with SessionLocal() as db:
            assert ArtifactStore(db).resolve_input(result["result"]["artifact_id"]).stat().st_size
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "read"
        db.commit()
    assert not invoke(client, agent, "diagram.flow", steps=steps)["allowed"]


def test_insight_tools_gateway(client, agent, root):
    (root / "sample.csv").write_text("key,val\nx,1\nx,2\n", encoding="utf-8")
    (root / "image.bin").write_bytes(b"\x89PNG\r\n\x1a\n")
    book = Workbook()
    book.active.merge_cells("A1:B1")
    book.save(root / "book.xlsx")
    allow(
        client,
        agent,
        ["data.missing", "data.pivot", "data.quantiles", "file.detect_type", "excel.merged_ranges"],
    )
    assert invoke(client, agent, "data.missing", path="sample.csv")["result"] == {"key": 0, "val": 0}
    pivot = invoke(client, agent, "data.pivot", path="sample.csv", row="key", column="val")["result"]
    assert pivot["items"] == [
        {"row": "x", "column": "1", "count": 1},
        {"row": "x", "column": "2", "count": 1},
    ]
    quantiles = invoke(client, agent, "data.quantiles", path="sample.csv", column="val")["result"]
    assert quantiles["median"] == 1.5
    assert invoke(client, agent, "file.detect_type", path="image.bin")["result"] == {"type": "png"}
    merged = invoke(client, agent, "excel.merged_ranges", path="book.xlsx")["result"]
    assert merged["items"][0]["range"] == "A1:B1"
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, ["text.normalize"])
    normalized = invoke(client, agent, "text.normalize", path="sample.csv")["result"]
    assert normalized["artifact_id"]


def test_local_document_copies(root, agent):
    grant = local_directory_grant_key(agent["id"])
    done = set()

    def run(name, **args):
        done.add(name)
        value = local_files.process(name, args, grant)
        if isinstance(value, dict):
            return value
        ext, body = value
        path = name + "." + ext
        (root / path).write_bytes(body)
        return path

    rows = [["name", "score"], ["=1+1", 3]]
    doc = run("word.create", title="hello", text="example")
    original = (root / doc).read_bytes()
    assert run("word.info", path=doc)["paragraphs"] == 2
    changed = run("word.replace", path=doc, old="example", new="updated")
    more = run("word.append", path=changed, text="end")
    assert run("word.read", path=more)["paragraphs"] == ["hello", "updated", "end"]
    table = run("word.add_table", path=doc, rows=rows)
    assert run("word.tables", path=table)["tables"][0][1][1] == "3"
    assert (root / doc).read_bytes() == original
    formatted = run("word.create", title="标题", text="正文\n## 二级\n### 三级\n- 项一\n- 项二\n1. 编号")
    appended = run("word.append", path=formatted, text="## 新节\n* 内容\n3. 续项\n4. 后项")
    result = Document(root / appended)
    assert [p.style.name for p in result.paragraphs] == [
        "Title",
        "Normal",
        "Heading 2",
        "Heading 3",
        "List Bullet",
        "List Bullet",
        "List Number",
        "Heading 2",
        "List Bullet",
        "List Number",
        "List Number",
    ]
    assert [p.text for p in result.paragraphs[7:]] == ["新节", "内容", "续项", "后项"]
    ids = [p._p.pPr.numPr.numId.val for p in result.paragraphs if p.style.name == "List Number"]
    assert ids[0] != ids[1] == ids[2]
    book = run("excel.create", sheet="Data", rows=rows)
    assert load_workbook(root / book).active["A2"].data_type == "s"
    more = run("excel.add_sheet", path=book, sheet="Other", rows=rows)
    assert len(run("excel.sheets", path=more)["sheets"]) == 2
    changed = run("excel.write", path=book, sheet="Data", row=3, column=2, rows=[[5]])
    assert run("excel.read", path=changed, sheet="Data", row=2, column=2, width=1, height=2)["rows"] == [[3], [5]]
    assert run("excel.summary", path=changed, sheet="Data", column=2)["mean"] == 4
    assert "'=1+1" in (root / run("excel.csv", path=book, sheet="Data")).read_text(encoding="utf-8-sig")
    slides = [{"title": "Title", "text": "demo"}]
    deck = run("ppt.create", slides=slides)
    more = run("ppt.append", path=deck, slides=slides)
    assert run("ppt.info", path=more)["slides"] == 2
    changed = run("ppt.replace", path=more, old="demo", new="done")
    assert "done" in run("ppt.read", path=changed, page=2)["text"]
    assert run("ppt.notes", path=deck, page=1)["notes"] == ""
    Image.new("RGB", (60, 40), "blue").save(root / "demo.png")
    png = "demo.png"
    for op, params, size in [
        ("resize", {"width": 30, "height": 30}, (30, 20)),
        ("rotate", {"angle": 90}, (40, 60)),
        ("crop", {"x": 1, "y": 2, "width": 15, "height": 12}, (15, 12)),
        ("convert", {"format": "jpeg"}, (60, 40)),
    ]:
        with Image.open(root / run("image." + op, path=png, **params)) as output:
            assert output.size == size
    joined = run("image.join", paths=[png, png])
    assert run("image.info", path=joined)["width"] == 120
    pdf = run("pdf.images", paths=[png, joined])
    assert run("pdf.text", path=pdf, page=1)["text"] == ""
    page = run("pdf.select", path=pdf, pages=[2])
    rotated = run("pdf.rotate", path=page, pages=[1], angle=90)
    merged = run("pdf.merge", paths=[pdf, rotated])
    assert run("pdf.info", path=merged)["pages"] == 3
    assert done == {
        n
        for n in local_catalog.TOOLS
        if n not in local_catalog.ARCHIVES
        and n not in local_catalog.DATA_TOOLS
        and n not in local_catalog.advanced_catalog.TOOLS
        and n not in local_catalog.pro_catalog.TOOLS
        and n not in local_catalog.developer_catalog.LOCAL
        and n not in local_catalog.api_examples.TOOLS
        and n not in local_catalog.quality_catalog.TOOLS
        and n not in local_catalog.EXTENSIONS
        and n not in local_catalog.deck_pipeline.TOOLS
        and n not in local_catalog.deck_studio.TOOLS
        and not n.startswith(("video.", "zip.", "tar.", "gzip."))
    }


@pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="FFmpeg required")
def test_local_video(root, agent):
    grant = local_directory_grant_key(agent["id"])
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=blue:size=160x120:duration=1",
            "-c:v",
            "libx264",
            "demo.mp4",
        ],
        cwd=root,
        check=True,
    )
    for op, extra in [
        ("frame", {"seconds": 0}),
        ("gif", {"seconds": 0, "duration": 0.5}),
        ("resize", {"width": 80}),
        ("trim", {"seconds": 0, "duration": 0.5}),
        ("mute", {}),
    ]:
        ext, body = local_files.process("video." + op, {"path": "demo.mp4", **extra}, grant)
        if ext == "mp4":
            (root / "out.mp4").write_bytes(body)
            info = local_files.process("video.info", {"path": "out.mp4"}, grant)
            assert info["width"] == (80 if op == "resize" else 160)
        else:
            with Image.open(io.BytesIO(body)) as picture:
                assert picture.format == ext.upper()


def test_sqlite_read_only_gateway(client, agent, root):
    path = root / "demo.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE orders(id INTEGER PRIMARY KEY, status TEXT, data BLOB,
                FOREIGN KEY(id) REFERENCES orders(id) ON DELETE CASCADE);
            CREATE INDEX state_idx ON orders(status);
            CREATE VIEW hidden AS SELECT * FROM orders;
            INSERT INTO orders VALUES (1,'open',x'0102'),(2,'open',NULL),(3,NULL,NULL);
        """)
    original = path.read_bytes()

    def run(action, **args):
        return invoke(client, agent, "database." + action, path="demo.db", **args)

    assert not run("tables")["allowed"]
    assert not run("count", table="orders")["allowed"]
    assert not run("storage")["allowed"]
    assert not run("quick_check")["allowed"]
    allow(client, agent, sqlite_tools.TOOLS)
    storage = run("storage")["result"]
    assert storage["total_bytes"] == len(original) == storage["page_count"] * storage["page_size"]
    assert storage["free_bytes"] == storage["free_pages"] * storage["page_size"]
    assert run("quick_check")["result"] == {"ok": True}
    assert not run("quick_check", sql="DELETE FROM orders")["allowed"]
    assert run("count", table="orders")["result"] == {"count": 3}
    assert run("count", table="hidden")["status"] != "succeeded"
    fk = run("foreign_keys", table="orders")["result"]["foreign_keys"][0]
    assert (fk["column"], fk["target_table"], fk["on_delete"]) == ("id", "orders", "CASCADE")
    assert run("tables")["result"]["tables"] == ["orders"]
    assert run("schema", table="orders")["result"]["columns"][0]["primary_key"] == 1
    assert run("indexes", table="orders")["result"]["indexes"][0]["columns"] == ["status"]
    request = {"table": "orders", "columns": ["id", "data"], "where": {"status": "open"}, "limit": 1}
    result = run("query", **request)["result"]
    assert result["truncated"] and result["rows"] == [[1, {"blob_bytes": 2}]]
    assert run("explain", **request)["result"]["plan"]
    assert run("query", table="orders", columns=["id"], where={"status": None})["result"]["rows"] == [[3]]
    assert run("query", table="orders", columns=["id"], where={"status": "' OR 1=1 --"})["result"]["rows"] == []
    for invalid in (
        {"sql": "DELETE FROM orders"},
        {"table": "hidden"},
        {"columns": ["bad"]},
        {"limit": 101},
        {"table": "orders; DROP TABLE orders"},
    ):
        assert run("query", **(request | invalid))["status"] != "succeeded"
    assert path.read_bytes() == original
    for name in sqlite_tools.TOOLS:
        assert not managed.workspace_tools(name, SimpleNamespace(), SimpleNamespace(), SimpleNamespace())
    (root.parent / "external.db").write_bytes(original)
    os.link(root.parent / "external.db", root / "linked.db")
    (root / "wal.db").write_bytes(original[:18] + b"\x02\x02" + original[20:])
    for bad in ("../external.db", "linked.db", "wal.db"):
        assert invoke(client, agent, "database.tables", path=bad)["status"] != "succeeded"


@pytest.mark.skipif(not shutil.which("git"), reason="requires git")
def test_git_inventory(client, agent, root, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=root,
            check=True,
            capture_output=True,
        )

    git("init", "-b", "main")
    (root / "demo file.txt").write_text("demo")
    git("add", "--", "demo file.txt")
    git("commit", "-m", "fixture")
    git("branch", "topic")
    git("tag", "v1")
    allow(client, agent, inspect_refs.TOOLS)

    def run(action, **args):
        return invoke(client, agent, "git." + action, repo=root.name, **args)

    branches = run("branches", limit=1)["result"]
    assert branches["truncated"] and branches["items"][0]["current"]
    assert run("tags")["result"]["items"][0]["name"] == "v1"
    for name in ("tracked_files", "changed_files"):
        assert run(name)["result"]["items"] == [{"path": "demo file.txt"}]
    assert not run("changed_files", revision="--all")["allowed"]
    git("switch", "topic")
    (root / "demo file.txt").write_text("topic")
    git("commit", "-am", "topic")
    git("switch", "main")
    (root / "demo file.txt").write_text("main")
    git("commit", "-am", "main")
    with pytest.raises(subprocess.CalledProcessError):
        git("merge", "topic")
    (root / "new.txt").write_text("new")
    git("add", "new.txt")
    assert run("conflicts")["result"]["items"] == [{"path": "demo file.txt"}]
    assert run("staged_files")["result"]["items"] == [{"path": "new.txt"}]
    (root / ".git/info/exclude").write_text("ignored.txt\n")
    (root / "ignored.txt").write_text("private")
    (root / "not tracked.txt").write_text("new")
    assert run("untracked_files")["result"]["items"] == [{"path": "not tracked.txt"}]
    (root / "new.txt").unlink()
    assert run("deleted_files")["result"]["items"] == [{"path": "new.txt"}]
    git("add", "-u", "--", "new.txt")
    assert run("deleted_files")["result"]["items"] == []
    with pytest.raises(AppError):
        run_git_tool("git.tags", {"repo": root.name}, directory_root=root / "outside", directory_access="read")


def test_presentation_delivery(client, agent, root):
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "edit"
        db.commit()
    allow(client, agent, ["ppt.create", "ppt.info", "ppt.set_notes", "ppt.notes"])
    slides = [{"title": "Test", "text": "Body"}]
    for params, size in [
        ({}, (12192000, 6858000)),
        ({"aspect_ratio": "4:3"}, (9144000, 6858000)),
        ({"width_emu": 10000000, "height_emu": 6000000}, (10000000, 6000000)),
    ]:
        deck = invoke(client, agent, "ppt.create", slides=slides, **params)["result"]["artifact_id"]
        info = invoke(client, agent, "ppt.info", artifact_id=deck)["result"]
        assert (info["width_emu"], info["height_emu"]) == size
    updated = invoke(client, agent, "ppt.set_notes", artifact_id=deck, page=1, notes="Narration")
    assert updated["status"] == "succeeded", updated
    assert updated["result"]["source_artifact_id"] == deck
    final = updated["result"]["artifact_id"]
    assert invoke(client, agent, "ppt.notes", artifact_id=final, page=1)["result"]["notes"] == "Narration"
    if shutil.which("soffice"):
        preview = client.get(f"/api/v1/artifacts/{final}/download?preview_pdf=true")
        assert preview.status_code == 200 and preview.content.startswith(b"%PDF-")
        assert client.get(f"/api/v1/artifacts/{final}/download").content.startswith(b"PK")
