import json
import os
import shutil
import time
from pathlib import Path
from urllib.request import urlopen

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolApproval
from app.services.agents.runtime import agent_runtime
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.tooling.workspace import dev_service, project_shell, project_tasks
from app.services.tooling.workspace.local_directory import local_directory_grant_key

HELPER = (
    Path(__file__).resolve().parents[3]
    / "rust-executor/target/debug"
    / ("prism-shell.exe" if os.name == "nt" else "prism-shell")
)


@pytest.fixture
def project(tmp_path, agent, monkeypatch):
    root = tmp_path / "test site"
    root.mkdir()
    config = tmp_path / "grant.txt"
    config.write_text(str(root), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(settings, "desktop_shell_command", str(HELPER))
    monkeypatch.setattr(settings, "executor_enabled", False)
    aid = agent["id"]
    with SessionLocal() as db:
        project_shell.register(db)
        project_shell.register(db)
        row = db.get(Agent, aid)
        row.directory_guard_enabled = True
        row.local_directory_access = "edit"
        row.local_directory_grant_key = local_directory_grant_key(aid)
        db.commit()
    (root / "package.json").write_text(
        json.dumps(
            {"name": "sample", "version": "1.0.0", "scripts": {"dev": "node dev.js", "build": "node build.js"}}
        )
    )
    (root / "build.js").write_text("require('fs').writeFileSync('built.txt','ok')")
    (root / "dev.js").write_text(
        "require('http').createServer((req,res)=>res.end('site'))"
        ".listen(Number(process.argv.at(-1)), '127.0.0.1',()=>console.log('site ready'))"
    )
    return root


def invoke(client, agent, name, **kwargs):
    res = client.post(f"/api/v1/agents/{agent['id']}/tools/shell.{name}/invoke", json={"arguments": kwargs})
    assert res.status_code == 200, res.text
    return res.json()


def enable(client, agent):
    if not (HELPER.exists() and shutil.which("node") and shutil.which("npm")):
        pytest.skip("Build prism-shell and install npm to run the desktop integration")
    url = f"/api/v1/agents/{agent['id']}"
    response = client.put(url + "/shell-settings", json={"mode": "local", "runtime": "node"})
    assert response.status_code == 200, response.text
    change = client.put(url + "/tool-access", json={"effect": "allow", "tools": sorted(project_shell.EXEC)})
    assert set(change.json()) == project_shell.EXEC, change.text
    with SessionLocal() as db:
        offered = {s["function"]["name"] for s in available_tool_specs(db, agent=db.get(Agent, agent["id"]))}
        assert set(project_shell.TOOLS) <= offered
        assert "shell.exec" not in offered


class Script(ModelProvider):
    def __init__(self, name, args):
        call = ToolCall(id="c", name="shell." + name, arguments=args)
        self.replies = [ModelReply(text="", tool_calls=(call,)), ModelReply(text="done")]

    async def generate(self, *, model, messages, tools=None):
        return self.replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


@pytest.fixture
def submit(client, conversation, monkeypatch):
    def send(name, **kwargs):
        provider = Script(name, kwargs)
        monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
        response = client.post(
            f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "test project"}
        )
        assert response.status_code == 202, response.text
        return response.json()

    return send


def approve(client, request):
    approval = request["approval_id"]
    assert approval, request
    response = client.post(f"/api/v1/approvals/{approval}/approve", json={})
    assert response.status_code == 200, response.text


def test_detection_and_policy(client, agent, project):
    tools = invoke(client, agent, "capabilities")["result"]["tools"]
    assert len(tools) == 69 and not tools["shell.build"]["allowed"]
    for name in (
        "shell.python.deps_check",
        "shell.python.fmt_check",
        "shell.python.collect",
        "shell.go.build",
        "shell.maven.validate",
        "shell.maven.compile",
        "shell.maven.test",
        "shell.maven.package",
        "shell.maven.verify",
        "shell.gradle.classes",
        "shell.gradle.test",
        "shell.gradle.build",
        "shell.gradle.tasks",
        "shell.gradle.dependencies",
        "shell.python.coverage",
        "shell.python.last_failed",
        "shell.python.lint_stats",
        "shell.rust.release",
        "shell.rust.features",
        "shell.rust.collect",
        "shell.go.modules",
        "shell.go.verify",
        "shell.go.collect",
        "shell.go.benchmark",
        "shell.go.test",
        "shell.go.coverage",
        "shell.go.vet",
        "shell.go.packages",
        "shell.python.packages",
        "shell.python.slow_tests",
        "shell.rust.duplicates",
        "shell.rust.all_targets",
        "shell.rust.tree",
        "shell.rust.doc",
        "shell.rust.doctest",
    ):
        assert not tools[name]["allowed"]
        assert not invoke(client, agent, name.removeprefix("shell."), command="whoami")["allowed"]
    assert invoke(client, agent, "project.detect")["result"]["manager"] == "npm"
    assert invoke(client, agent, "scripts")["result"]["scripts"]["build"] == "node build.js"
    assert "os" in invoke(client, agent, "environment")["result"]
    assert invoke(client, agent, "which", program="node")["result"]["program"] == "node"
    assert not invoke(client, agent, "which", program="../evil")["allowed"]
    assert not invoke(client, agent, "build", command="whoami")["allowed"]
    assert not invoke(client, agent, "build")["allowed"]
    (project / "package.json").write_text("{")
    assert invoke(client, agent, "scripts")["status"] != "succeeded"


@pytest.mark.parametrize(
    "kind,manifest,script",
    [
        ("maven", "pom.xml", "mvnw.cmd" if os.name == "nt" else "mvnw"),
        ("gradle", "build.gradle.kts", "gradlew.bat" if os.name == "nt" else "gradlew"),
    ],
)
def test_java_wrapper_approval(client, agent, project, submit, kind, manifest, script):
    enable(client, agent)
    (project / "package.json").unlink()
    (project / manifest).write_text("fixture")
    assert kind in invoke(client, agent, "project.detect")["result"]["projects"]
    assert invoke(client, agent, "which", program="java")["result"]["program"] == "java"
    wrapper = project / script
    wrapper.write_text("@echo ran>proof\n" if os.name == "nt" else "#!/bin/sh\necho ran > proof\n")
    wrapper.chmod(0o755)
    request = submit(kind + ".test")
    wrapper.write_text(wrapper.read_text() + "\n")
    approve(client, request)
    assert not (project / "proof").exists()
    approve(client, submit(kind + ".test"))
    assert (project / "proof").exists()


@pytest.mark.parametrize("language", ["python", "rust", "go"])
def test_language_projects_without_node_manifest(client, agent, project, submit, language):
    if language == "go" and not shutil.which("go"):
        pytest.skip("requires Go")
    if language == "rust" and not shutil.which("cargo"):
        pytest.skip("requires Rust")
    (project / "package.json").unlink()
    enable(client, agent)
    if language == "python":
        manifest = project / "pyproject.toml"
        manifest.write_text('[project]\nname="demo"\nversion="1.0.0"\n')
        (project / "test_demo.py").write_text(
            "import unittest\nfrom pathlib import Path\n"
            "class Demo(unittest.TestCase):\n    def test_demo(self): Path('proof').touch()\n"
        )
    elif language == "go":
        assert invoke(client, agent, "which", program="go")["result"]["available"]
        manifest = project / "go.mod"
        manifest.write_text("module example.org/demo\n\ngo 1.20\n")
        (project / "demo_test.go").write_text(
            'package demo\nimport ("testing"; "os")\n'
            "func TestDemo(t *testing.T) {\n"
            '    if err := os.WriteFile("proof", nil, 0600); err != nil { t.Fatal(err) }\n'
            "}\n"
        )
    else:
        manifest = project / "Cargo.toml"
        manifest.write_text('[package]\nname="demo"\nversion="1.0.0"\nedition="2021"\n')
        (project / "src").mkdir()
        (project / "src/lib.rs").write_text('#[test] fn test_demo() {std::fs::write("proof", "ok").unwrap();}')
    assert language in invoke(client, agent, "project.detect")["result"]["projects"]
    task = language + ".test"
    assert not invoke(client, agent, task, command="echo unexpected")["allowed"]
    request = submit(task)
    assert not (project / "proof").exists()
    manifest.write_text(manifest.read_text() + "\n")
    approve(client, request)
    assert not (project / "proof").exists()
    approve(client, submit(task))
    assert (project / "proof").exists()


def test_local_build_and_stale_manifest(client, agent, project, submit):
    enable(client, agent)
    request = submit("build")
    assert not (project / "built.txt").exists()
    with SessionLocal() as db:
        snap = db.get(ToolApproval, request["approval_id"]).arguments["_prism_shell"]
        assert snap["command"] == "npm run build"
    manifest = project / "package.json"
    manifest.write_text(manifest.read_text() + " ")
    approve(client, request)
    assert not (project / "built.txt").exists()
    approve(client, submit("build"))
    assert (project / "built.txt").read_text() == "ok"


def test_read_only_project_and_revocation(client, agent, project, tmp_path):
    with SessionLocal() as db:
        db.get(Agent, agent["id"]).local_directory_access = "read"
        db.commit()
    assert invoke(client, agent, "scripts")["allowed"]
    assert not invoke(client, agent, "install")["allowed"]
    assert not invoke(client, agent, "build")["allowed"]
    (tmp_path / "grant.txt").write_text(str(tmp_path), encoding="utf8")
    assert not invoke(client, agent, "scripts")["allowed"]


@pytest.mark.parametrize("script", ["test", "lint", "typecheck"])
def test_verification_requires_approval(client, agent, project, submit, script):
    enable(client, agent)
    manifest = project / "package.json"
    data = json.loads(manifest.read_text())
    data["scripts"][script] = "node build.js"
    manifest.write_text(json.dumps(data))
    request = submit(script)
    with SessionLocal() as db:
        snap = db.get(ToolApproval, request["approval_id"]).arguments["_prism_shell"]
        assert snap["command"] == f"npm run {script}"
    assert not (project / "built.txt").exists()
    approve(client, request)
    assert (project / "built.txt").read_text() == "ok"


def test_install(client, agent, project, submit):
    enable(client, agent)
    (project / ".npmrc").write_text("offline=true\naudit=false\nfund=false\n")
    manifest = project / "package.json"
    data = json.loads(manifest.read_text())
    data["scripts"]["postinstall"] = "node build.js"
    manifest.write_text(json.dumps(data))
    assert not invoke(client, agent, "install")["approval_id"]
    request = submit("install")
    assert not (project / "package-lock.json").exists()
    approve(client, request)
    assert (project / "package-lock.json").exists()
    assert not (project / "built.txt").exists()


def test_service(client, agent, project, submit):
    enable(client, agent)
    port = invoke(client, agent, "port.allocate")["result"]["port"]
    grant = local_directory_grant_key(agent["id"])
    with pytest.raises(AppError):
        dev_service.check_port("another-agent", grant, port)
    with pytest.raises(AppError):
        dev_service.check_port(agent["id"], "other-project", port)
    assert not invoke(client, agent, "dev.start", port=port - 1)["approval_id"]
    request = submit("dev.start", port=port)
    assert not invoke(client, agent, "dev.status")["result"]["running"]
    approve(client, request)
    for _ in range(20):
        state = invoke(client, agent, "dev.status")["result"]
        if state["ready"] or not state["running"]:
            break
        time.sleep(0.2)
    try:
        logs = invoke(client, agent, "dev.logs")
        assert state["ready"], logs
        assert "site ready" in logs["result"]["output"]
        with pytest.raises(AppError):
            dev_service.manage("another-agent", grant, "shell.dev.logs", {}, None)
        with pytest.raises(AppError):
            dev_service.manage(agent["id"], "other-project", "shell.dev.logs", {}, None)
        with urlopen(state["url"], timeout=3) as response:
            assert response.read() == b"site"
        assert invoke(client, agent, "dev.stop", service_id="0" * 32)["status"] != "succeeded"
        health = invoke(client, agent, "dev.health")["result"]
        assert health["healthy"] and health["http_status"] == 200
        assert invoke(client, agent, "dev.diagnose")["result"]["state"] == "ready"
        old = state["service_id"]
        restart = submit("dev.restart", service_id=old)
        assert invoke(client, agent, "dev.status")["result"]["service_id"] == old
        approve(client, restart)
        state = invoke(client, agent, "dev.status")["result"]
        assert state["service_id"] != old and state["port"] == port and state["ready"], state
        assert invoke(client, agent, "dev.stop", service_id=old)["status"] != "succeeded"
    finally:
        if state["running"]:
            assert not invoke(client, agent, "dev.stop", service_id=state["service_id"])["result"]["running"]


def test_background_build(client, agent, project, submit):
    enable(client, agent)
    (project / "build.js").write_text("console.log('build done')")
    request = submit("task.start", task="build")
    assert not invoke(client, agent, "task.list")["result"]["tasks"]
    approve(client, request)
    tasks = invoke(client, agent, "task.list")["result"]["tasks"]
    assert len(tasks) == 1
    args = {"task_id": tasks[0]["task_id"]}
    assert invoke(client, agent, "task.wait", **args)["result"]["state"] == "succeeded"
    assert "build done" in invoke(client, agent, "task.output", **args)["result"]["output"]
    for owner, grant in [("other", local_directory_grant_key(agent["id"])), (agent["id"], "other")]:
        with pytest.raises(AppError):
            project_tasks.manage(owner, grant, "shell.task.output", args, None)


def test_startup_diagnosis_without_raw_logs(client, agent, project, submit):
    enable(client, agent)
    (project / "dev.js").write_text("console.error('EADDRINUSE sensitive-log');process.exit(1)")
    port = invoke(client, agent, "port.allocate")["result"]["port"]
    approve(client, submit("dev.start", port=port))
    result = invoke(client, agent, "dev.diagnose")["result"]
    assert result["state"] == "exited" and "port_in_use" in result["signals"]
    assert "sensitive-log" not in json.dumps(result)
    assert not invoke(client, agent, "dev.health")["result"]["healthy"]


def test_cancel_background(client, agent, project, submit):
    enable(client, agent)
    (project / "build.js").write_text("setInterval(()=>{},1000)")
    approve(client, submit("task.start", task="build"))
    task = invoke(client, agent, "task.list")["result"]["tasks"][0]
    args = {"task_id": task["task_id"]}
    try:
        assert invoke(client, agent, "task.status", **args)["result"]["state"] == "running"
    finally:
        assert invoke(client, agent, "task.cancel", **args)["result"]["state"] == "cancelled"


def test_task_rechecks_build_permission(client, agent, project, submit):
    enable(client, agent)
    request = submit("task.start", task="build")
    url = f"/api/v1/agents/{agent['id']}/tool-access"
    assert client.put(url, json={"effect": "deny", "tools": ["shell.build"]}).json() == ["shell.build"]
    approve(client, request)
    assert not invoke(client, agent, "task.list")["result"]["tasks"]
    assert not (project / "built.txt").exists()
