import asyncio
import io
import json
import os
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from docx import Document

from app.core.config import settings
from app.core.errors import AppError
from app.core.errors import AppError as AppErrorType
from app.db.session import SessionLocal
from app.models.entities import Agent, Run, ToolArtifact, ToolInvocation, now_utc
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.artifacts.workspace_image import collect_workspace_images
from app.services.knowledge_base import ocr as ocr_module
from app.services.knowledge_base import parsing
from app.services.tooling.core.gateway import ToolGateway
from app.services.tooling.workspace import local_directory
from app.services.tooling.workspace.local_directory import (
    DOCUMENT_TOOL_NAME,
    TOOL_NAME,
    WRITE_TOOL_NAME,
    check_workspace_links,
    create_local_file,
    edit_local_file,
    export_workspace_zip,
    local_directory_grant_key,
    make_local_directory,
    modify_local_file,
    move_local_file,
    read_local_document,
    read_local_file,
)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    config = tmp_path / "local-directory.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    return root


@pytest.mark.skipif(os.name != "nt", reason="Windows file move")
def test_authorized_move_approval_scope(client, agent, folder, monkeypatch):
    monkeypatch.setattr(settings, "artifact_dir", str(folder))
    with SessionLocal() as db:
        local_directory.ensure_local_directory_tool(db)
        db.commit()
    url = f"/api/v1/agents/{agent['id']}"
    (folder / "a.txt").write_text("sample")
    (folder / "sub").mkdir()
    (folder / "default" / "agents").mkdir(parents=True)

    def move(source, destination):
        args = {"path": source, "destination": destination, "purpose": "整理文件"}
        return client.post(f"{url}/tools/local_directory.move/invoke", json={"arguments": args}).json()

    assert client.patch(url, json={"local_directory_access": "read"}).status_code == 200
    assert move("a.txt", "b.txt")["error_code"] == "policy_denied"
    assert client.patch(url, json={"local_directory_access": "edit"}).status_code == 200
    assert move("a.txt", "b.txt")["status"] == "succeeded"
    assert move("b.txt", "sub/c.TXT")["status"] == "succeeded"
    assert move("sub/c.TXT", "c.csv")["status"] == "pending_approval"
    assert move("sub/c.TXT", "default/agents/c.txt")["status"] == "pending_approval"
    assert move("sub/c.TXT", "../c.txt")["error_code"] == "policy_denied"
    assert (folder / "sub/c.TXT").read_text() == "sample"


def test_directory_grant_status_and_explicit_repair(client, agent, folder):
    url = f"/api/v1/agents/{agent['id']}"
    status = f"{url}/directory-grant"
    assert client.get(status).json() is False
    assert client.patch(url, json={"local_directory_access": "edit"}).status_code == 200
    assert client.get(status).json() is True
    config = Path(settings.local_directory_config_file)
    config.write_text("{}", encoding="utf-8")
    assert client.get(status).json() is False
    refresh = {"refresh_local_directory_grant": True}
    assert client.patch(url, json=refresh).status_code == 422
    replacement = folder.parent / "replacement"
    replacement.mkdir()
    config.write_text(json.dumps({agent["id"]: str(replacement)}), encoding="utf-8")
    assert client.get(status).json() is False
    assert client.patch(url, json=refresh).status_code == 200
    assert client.get(status).json() is True


def test_reads_text_from_selected_directory(folder):
    (folder / "docs").mkdir()
    (folder / "docs" / "note.md").write_text("你好", encoding="utf-8")
    assert read_local_file({"path": "docs/note.md"})["text"] == "你好"


def test_agent_directories_are_isolated(tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "note.txt").write_text("first", encoding="utf-8")
    (second / "note.txt").write_text("second", encoding="utf-8")
    config = tmp_path / "local-directory.txt"
    config.write_text(json.dumps({"agent-1": str(first), "agent-2": str(second)}), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))

    first_grant = local_directory_grant_key("agent-1")
    second_grant = local_directory_grant_key("agent-2")

    assert first_grant != second_grant
    assert read_local_file({"path": "note.txt"}, grant_key=first_grant)["text"] == "first"
    assert read_local_file({"path": "note.txt"}, grant_key=second_grant)["text"] == "second"


@pytest.mark.parametrize(
    "path",
    ["../outside.txt", r"..\outside.txt", "/outside.txt", "C:/outside.txt", "file.txt:stream", "NUL.txt"],
)
def test_rejects_paths_outside_directory(folder, path):
    (folder.parent / "outside.txt").write_text("secret", encoding="utf-8")
    with pytest.raises(AppError):
        read_local_file({"path": path})


def test_rejects_hard_link_to_external_file(folder):
    external = folder.parent / "outside.txt"
    external.write_text("secret", encoding="utf-8")
    os.link(external, folder / "alias.txt")
    with pytest.raises(AppError):
        read_local_file({"path": "alias.txt"})
    with pytest.raises(AppError):
        modify_local_file({"path": "alias.txt", "text": "changed"})
    assert external.read_text(encoding="utf-8") == "secret"


def test_modify_existing_text_file(folder):
    target = folder / "note.md"
    target.write_text("original text", encoding="utf-8")
    assert modify_local_file({"path": "note.md", "text": "更新"})["bytes_written"] == 6
    assert target.read_text(encoding="utf-8") == "更新"


def test_checkpoint_rewind_refuses_later_edit(folder):
    target = folder / "note.md"
    target.write_bytes(b"before\r\n")
    snapshots = []
    modify_local_file(
        {"path": "note.md", "text": "after\n"},
        before_write=lambda before, after: snapshots.append((before, after)),
    )
    before, after = snapshots[0]
    target.write_bytes(b"later")
    with pytest.raises(AppError) as error:
        modify_local_file({"path": "note.md", "text": before}, expected_text=after)
    assert error.value.status_code == 409
    assert target.read_bytes() == b"later"
    target.write_bytes(after.encode())
    modify_local_file({"path": "note.md", "text": before}, expected_text=after)
    assert target.read_bytes() == b"before\r\n"


def test_checkpoint_api_preview_and_rewind(client, agent, folder):
    target = folder / "note.md"
    target.write_bytes(b"after\n")
    created = folder / "created.md"
    created.write_bytes(b"new\n")
    run_id = f"run_{uuid4().hex}"
    grant = local_directory_grant_key()
    with SessionLocal() as db:
        db.query(Agent).filter(Agent.id == agent["id"]).update(
            {
                Agent.local_directory_access: "edit",
                Agent.local_directory_grant_key: grant,
            }
        )
        db.add(
            Run(
                id=run_id,
                agent_id=agent["id"],
                tenant_id="default",
                status="succeeded",
                finished_at=now_utc(),
            )
        )
        db.add(
            ToolInvocation(
                run_id=run_id,
                agent_id=agent["id"],
                tenant_id="default",
                tool_name="local_directory.modify",
                status="succeeded",
                file_checkpoint={"grant_key": grant, "path": "note.md", "before": "before\n", "after": "after\n"},
            )
        )
        db.add(
            ToolInvocation(
                run_id=run_id,
                agent_id=agent["id"],
                tenant_id="default",
                tool_name="local_directory.create",
                status="succeeded",
                file_checkpoint={"grant_key": grant, "path": "created.md", "before": None, "after": "new\n"},
            )
        )
        db.commit()
    url = f"/api/v1/runs/{run_id}/file-checkpoints"
    preview = client.get(url).json()
    assert preview["can_rewind"]
    assert any("-before\n+after\n" in file["diff"] for file in preview["files"])
    created.write_bytes(b"user edit\n")
    assert client.post(f"{url}/rewind").status_code == 409
    assert target.read_bytes() == b"after\n"
    created.write_bytes(b"new\n")
    assert client.post(f"{url}/rewind").status_code == 200
    assert target.read_bytes() == b"before\n"
    assert not created.exists()
    assert client.post(f"{url}/rewind").status_code == 409


def test_modify_does_not_create_file(folder):
    with pytest.raises(AppError):
        modify_local_file({"path": "missing.txt", "text": "new"})
    assert not (folder / "missing.txt").exists()


def test_create_new_text_without_overwriting(folder):
    (folder / "docs").mkdir()
    path = "docs/资料.md"
    assert create_local_file({"path": path, "text": "你好"})["bytes_written"] == 6
    with pytest.raises(AppError):
        create_local_file({"path": path, "text": "replace"})
    assert (folder / path).read_text(encoding="utf-8") == "你好"


def test_download_saves_binary_without_overwriting(folder, monkeypatch):
    async def fetch(**kwargs):
        assert kwargs["binary"]
        return {"status": 200, "truncated": False, "content": b"\x00\xff"}

    monkeypatch.setattr(local_directory.settings, "web_fetch_enabled", True)
    monkeypatch.setattr("app.services.governance.data_egress.check_destination", lambda *_: None)
    monkeypatch.setattr("app.workflows.http_node.fetch_http", fetch)
    arguments = {"url": "https://example.com/image.png", "path": "image.png"}
    grant_key = local_directory.local_directory_grant_key()
    assert asyncio.run(local_directory.download_local_file(arguments, grant_key=grant_key))["bytes_written"] == 2
    with pytest.raises(AppError):
        asyncio.run(local_directory.download_local_file(arguments, grant_key=grant_key))
    assert (folder / "image.png").read_bytes() == b"\x00\xff"


def test_workspace_checks_links_and_exports_files(folder):
    (folder / "assets").mkdir()
    (folder / "assets/style.css").write_text("", encoding="utf-8")
    (folder / "index.html").write_text('<link href="assets/style.css"><img src="missing.png">', encoding="utf-8")
    key = local_directory_grant_key()
    result = check_workspace_links({"path": "index.html"}, grant_key=key)
    assert result["missing_or_unreadable"] == [{"reference": "missing.png", "target": "missing.png"}]
    arguments = {"path": "site.zip", "files": ["index.html", "assets/style.css"]}
    assert export_workspace_zip(arguments, grant_key=key)["files"] == 2
    with ZipFile(folder / "site.zip") as archive:
        assert archive.namelist() == arguments["files"]
    with pytest.raises(AppError):
        export_workspace_zip(arguments, grant_key=key)


def test_move_keeps_existing_destination(folder):
    if os.name != "nt":
        pytest.skip("Windows desktop tool")
    (folder / "src.txt").write_text("source", encoding="utf-8")
    (folder / "existing.txt").write_text("existing", encoding="utf-8")
    key = local_directory_grant_key()
    with pytest.raises(AppError):
        move_local_file({"path": "src.txt", "destination": "existing.txt"}, grant_key=key)
    assert (folder / "existing.txt").read_text(encoding="utf-8") == "existing"
    assert (folder / "src.txt").exists()
    move_local_file({"path": "src.txt", "destination": "renamed.txt"}, grant_key=key)
    assert (folder / "renamed.txt").read_text(encoding="utf-8") == "source"
    assert not (folder / "src.txt").exists()


def test_mkdir_confines_creation_to_authorized_directory(folder):
    assert make_local_directory({"path": "assets"})["created"]
    assert make_local_directory({"path": "assets/css"})["created"]
    assert make_local_directory({"path": "missing/child"})["created"]
    assert (folder / "assets/css").is_dir()
    assert (folder / "missing/child").is_dir()
    for path in ("assets", "../outside"):
        with pytest.raises(AppError):
            make_local_directory({"path": path})


def test_create_creates_missing_parent_folders(folder):
    result = create_local_file({"path": "nested/deep/out.txt", "text": "ready"})
    assert result["bytes_written"] == 5
    assert (folder / "nested/deep/out.txt").read_text(encoding="utf-8") == "ready"


def test_failed_mkdir_receipt_is_released_for_retry(client, agent, folder):
    with SessionLocal() as db:
        local_directory.ensure_local_directory_tool(db)
        db.commit()
    assert (
        client.patch(f"/api/v1/agents/{agent['id']}", json={"local_directory_access": "edit"}).status_code == 200
    )
    grant = local_directory_grant_key()
    with SessionLocal() as db:
        owner = db.get(Agent, agent["id"])
        owner.local_directory_grant_key = grant
        db.commit()
    (folder / "exists").mkdir()
    arguments = {"path": "exists"}

    def invoke():
        with SessionLocal() as db:
            return asyncio.run(
                ToolGateway(db).invoke(
                    run_id="run-mkdir-retry",
                    agent_id=agent["id"],
                    tool_name="local_directory.mkdir",
                    arguments=arguments,
                )
            )

    first = invoke()
    assert first.status == "failed"
    assert first.error_code == "tool_execution_failed"
    (folder / "exists").rmdir()
    second = invoke()
    assert second.status == "succeeded", second
    assert (folder / "exists").is_dir()


def test_create_refuses_external_parent(folder):
    external = folder.parent / "elsewhere"
    external.mkdir()
    redirected = folder / "redirected"
    try:
        redirected.symlink_to(external, target_is_directory=True)
    except OSError as exc:
        pytest.skip(str(exc))
    with pytest.raises(AppError):
        create_local_file({"path": "redirected/out.txt", "text": "denied"})
    assert not (external / "out.txt").exists()


def test_failed_create_receipt_is_released_for_retry(client, agent, folder):
    with SessionLocal() as db:
        local_directory.ensure_local_directory_tool(db)
        db.commit()
    assert (
        client.patch(f"/api/v1/agents/{agent['id']}", json={"local_directory_access": "edit"}).status_code == 200
    )
    with SessionLocal() as db:
        owner = db.get(Agent, agent["id"])
        owner.local_directory_grant_key = local_directory_grant_key()
        db.commit()
    (folder / "note.txt").write_text("existing", encoding="utf-8")
    arguments = {"path": "note.txt", "text": "replacement"}

    def invoke():
        with SessionLocal() as db:
            return asyncio.run(
                ToolGateway(db).invoke(
                    run_id="run-create-retry",
                    agent_id=agent["id"],
                    tool_name="local_directory.create",
                    arguments=arguments,
                )
            )

    first = invoke()
    assert first.status == "failed"
    assert first.error_code == "validation_error"
    (folder / "note.txt").unlink()
    second = invoke()
    assert second.status == "succeeded", second
    assert (folder / "note.txt").read_text(encoding="utf-8") == "replacement"


def test_gateway_enforces_directory_access_modes(client, agent, folder):
    (folder / "note.txt").write_text("workspace", encoding="utf-8")
    created = client.post(
        "/api/v1/tools",
        json={
            "name": TOOL_NAME,
            "execution_type": "builtin",
            "read_only": True,
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    )
    assert created.status_code == 201, created.text
    endpoint = f"/api/v1/agents/{agent['id']}/tools/{TOOL_NAME}/invoke"
    payload = {"arguments": {"path": "note.txt"}}
    assert client.post(endpoint, json=payload).json()["error_code"] == "policy_denied"
    agent_url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(agent_url, json={"local_directory_access": "read"}).status_code == 200
    outcome = client.post(endpoint, json=payload).json()
    assert outcome["status"] == "succeeded", outcome
    assert outcome["result"]["text"] == "workspace"

    created = client.post(
        "/api/v1/tools",
        json={
            "name": WRITE_TOOL_NAME,
            "execution_type": "builtin",
            "read_only": False,
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "text": {"type": "string"}},
                "required": ["path", "text"],
                "additionalProperties": False,
            },
        },
    )
    assert created.status_code == 201, created.text
    write_url = f"/api/v1/agents/{agent['id']}/tools/{WRITE_TOOL_NAME}/invoke"
    write_payload = {"arguments": {"path": "note.txt", "text": "updated"}}

    def offered_names():
        with SessionLocal() as db:
            current = db.get(Agent, agent["id"])
            assert current.directory_guard_enabled
            return {spec["function"]["name"] for spec in available_tool_specs(db, agent=current)}

    assert WRITE_TOOL_NAME not in offered_names()
    assert client.post(write_url, json=write_payload).json()["error_code"] == "policy_denied"
    assert client.patch(agent_url, json={"local_directory_access": "edit"}).status_code == 200
    assert WRITE_TOOL_NAME in offered_names()
    assert client.post(write_url, json=write_payload).json()["status"] == "succeeded"
    assert (folder / "note.txt").read_text(encoding="utf-8") == "updated"
    other = folder.parent / "new-folder"
    other.mkdir()
    (other / "note.txt").write_text("not authorized", encoding="utf-8")
    Path(settings.local_directory_config_file).write_text(str(other), encoding="utf-8")
    assert client.post(endpoint, json=payload).json()["error_code"] == "policy_denied"
    # 普通保存（哪怕回传了同一个 access）不能把旧授权自动续到新目录上。
    saved = client.patch(
        agent_url,
        json={"description": "saved elsewhere", "local_directory_access": "edit"},
    )
    assert saved.status_code == 200, saved.text
    assert client.post(endpoint, json=payload).json()["error_code"] == "policy_denied"
    # 只有显式重新授权才刷新 grant key。
    refreshed = client.patch(
        agent_url,
        json={"local_directory_access": "edit", "refresh_local_directory_grant": True},
    )
    assert refreshed.status_code == 200, refreshed.text
    assert client.post(endpoint, json=payload).json()["result"]["text"] == "not authorized"
    revoked = client.patch(agent_url, json={"local_directory_access": "deny"})
    assert revoked.status_code == 200
    assert revoked.json()["directory_guard_enabled"] is True
    assert client.post(endpoint, json=payload).json()["error_code"] == "policy_denied"


# ---------------------------------------------------------------------------
# edit：片段替换（要求唯一命中）
# ---------------------------------------------------------------------------


def test_edit_replaces_unique_snippet(folder):
    target = folder / "app.py"
    target.write_text("a = 1\nb = 2\n", encoding="utf-8")

    result = edit_local_file({"path": "app.py", "old": "b = 2", "new": "b = 3"})

    assert result["replacements"] == 1
    assert target.read_text(encoding="utf-8") == "a = 1\nb = 3\n"


def test_edit_rejects_ambiguous_snippet(folder):
    target = folder / "app.py"
    target.write_text("x = 1\nx = 1\n", encoding="utf-8")

    with pytest.raises(AppError) as error:
        edit_local_file({"path": "app.py", "old": "x = 1", "new": "x = 2"})

    assert error.value.status_code == 409
    assert error.value.details["occurrences"] == 2
    assert target.read_text(encoding="utf-8") == "x = 1\nx = 1\n"


def test_edit_all_replaces_every_occurrence(folder):
    target = folder / "app.py"
    target.write_text("x = 1\nx = 1\n", encoding="utf-8")

    result = edit_local_file({"path": "app.py", "old": "x = 1", "new": "x = 2", "all": True})

    assert result["replacements"] == 2
    assert target.read_text(encoding="utf-8") == "x = 2\nx = 2\n"


def test_edit_missing_snippet_is_reported(folder):
    target = folder / "app.py"
    target.write_text("a = 1\n", encoding="utf-8")

    with pytest.raises(AppError) as error:
        edit_local_file({"path": "app.py", "old": "b = 2", "new": "b = 3"})

    assert error.value.status_code == 409
    assert "没有找到" in error.value.message


def test_edit_records_checkpoint(folder):
    target = folder / "app.py"
    # 用字节写，避免 Windows 把 \n 翻译成 \r\n，让断言与平台无关。
    target.write_bytes(b"before\n")
    snapshots = []

    edit_local_file(
        {"path": "app.py", "old": "before", "new": "after"},
        before_write=lambda before, after: snapshots.append((before, after)),
    )

    assert snapshots == [("before\n", "after\n")]


# ---------------------------------------------------------------------------
# read_document：把 pdf / office 抽成纯文本（local_directory.read 只认 UTF-8）
# ---------------------------------------------------------------------------


def _docx_bytes(paragraphs: list[str]) -> bytes:
    document = Document()
    for line in paragraphs:
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_reads_text_out_of_a_word_document(folder):
    (folder / "plan.docx").write_bytes(_docx_bytes(["季度预算", "冻结非必要支出"]))

    result = read_local_document({"path": "plan.docx"}, grant_key=local_directory_grant_key())

    assert "季度预算" in result["text"]
    assert "冻结非必要支出" in result["text"]
    assert result["eof"] is True
    assert result["chars"] == len(result["text"])


def test_document_paging_stops_at_the_end(folder):
    body = "第一段。\n" * 40
    # 用字节写，避免 Windows 把 \n 翻译成 \r\n，让断言与平台无关。
    (folder / "long.md").write_bytes(body.encode("utf-8"))
    key = local_directory_grant_key()

    full = read_local_document({"path": "long.md"}, grant_key=key)
    assert full["eof"] is True
    assert full["chars"] > 100

    first = read_local_document({"path": "long.md", "limit": 10}, grant_key=key)
    assert first["text"] == full["text"][:10]
    assert first["eof"] is False
    assert "eof=false" in first["hint"]

    # offset 是**抽出来的文本**的字符偏移，与文件字节无关
    rest = read_local_document({"path": "long.md", "offset": 5, "limit": 10}, grant_key=key)
    assert rest["text"] == full["text"][5:15]


def test_document_read_is_confined_and_read_only(folder):
    (folder.parent / "outside.docx").write_bytes(_docx_bytes(["secret"]))
    key = local_directory_grant_key()

    for path in ("../outside.docx", "/outside.docx", "C:/outside.docx"):
        with pytest.raises(AppError):
            read_local_document({"path": path}, grant_key=key)

    # 换目录 = 授权失效：旧 grant_key 不能继续读
    other = folder.parent / "other"
    other.mkdir()
    (other / "note.md").write_text("elsewhere", encoding="utf-8")
    Path(settings.local_directory_config_file).write_text(str(other), encoding="utf-8")
    with pytest.raises(AppError):
        read_local_document({"path": "note.md"}, grant_key=key)


def test_image_document_is_attached_instead_of_failing(folder):
    """截图没有文本层，但不该报错：登记成产物（视觉通道）+ OCR 兜底。"""
    (folder / "scan.png").write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
            "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
            "00000049454e44ae426082"
        )
    )

    result = read_local_document({"path": "scan.png"}, grant_key=local_directory_grant_key())

    assert result["kind"] == "image"
    assert result["eof"] is True
    # 直接调用没有运行上下文，登记不了产物——提示里要说清楚，而不是假装成功
    assert result["artifacts"] == []
    assert "OCR" in result["hint"]


def test_image_document_returns_ocr_text_when_available(folder, monkeypatch):
    class FakeOcr:
        name = "fake"

        def ocr(self, filename, data, pages=None):
            return {0: "截图里的字：预算已超支"}

    monkeypatch.setattr(ocr_module, "get_ocr_provider", lambda: FakeOcr())
    (folder / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")

    result = read_local_document({"path": "shot.png"}, grant_key=local_directory_grant_key())

    assert result["kind"] == "image"
    assert result["text"] == "截图里的字：预算已超支"


def test_scanned_pdf_falls_back_to_ocr(folder, monkeypatch):
    class FakeOcr:
        name = "fake"

        def ocr(self, filename, data, pages=None):
            return {0: "扫描件第一页"}

    def no_text(filename, data):
        raise AppErrorType("VALIDATION_ERROR", "解析后没有可用文本", status_code=422)

    monkeypatch.setattr(parsing, "extract_text", no_text)
    monkeypatch.setattr(ocr_module, "get_ocr_provider", lambda: FakeOcr())
    (folder / "scan.pdf").write_bytes(b"%PDF-1.4 fake")

    result = read_local_document({"path": "scan.pdf"}, grant_key=local_directory_grant_key())

    assert result["kind"] == "text"
    assert result["text"] == "扫描件第一页"


def _ensure_document_tool(client) -> None:
    """注册读文档工具；平台可能已经按租户播种过（重复注册是 409）。"""
    response = client.post(
        "/api/v1/tools",
        json={
            "name": DOCUMENT_TOOL_NAME,
            "execution_type": "builtin",
            "read_only": True,
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    )
    assert response.status_code in (201, 409), response.text


def test_document_tool_goes_through_the_directory_gate(client, agent, folder):
    """注册上去还不够，必须过 PolicyEngine 的目录授权门。"""
    (folder / "brief.docx").write_bytes(_docx_bytes(["投标截止 3 月 1 日"]))
    _ensure_document_tool(client)

    endpoint = f"/api/v1/agents/{agent['id']}/tools/{DOCUMENT_TOOL_NAME}/invoke"
    payload = {"arguments": {"path": "brief.docx"}}
    assert client.post(endpoint, json=payload).json()["error_code"] == "policy_denied"

    agent_url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(agent_url, json={"local_directory_access": "read"}).status_code == 200
    outcome = client.post(endpoint, json=payload).json()
    assert outcome["status"] == "succeeded", outcome
    assert "投标截止" in outcome["result"]["text"]


def test_image_document_is_registered_as_an_artifact(client, agent, folder):
    """图片不能只给 OCR 文字：必须落成产物，运行时下一轮才看得见它。"""
    (folder / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\nfake-image-body")
    _ensure_document_tool(client)
    agent_url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(agent_url, json={"local_directory_access": "read"}).status_code == 200

    outcome = client.post(
        f"/api/v1/agents/{agent['id']}/tools/{DOCUMENT_TOOL_NAME}/invoke",
        json={"arguments": {"path": "shot.png"}},
    ).json()

    assert outcome["status"] == "succeeded", outcome
    artifacts = outcome["result"]["artifacts"]
    assert len(artifacts) == 1
    assert artifacts[0]["media_type"] == "image/png"
    # 登记进产物表，`_attach_workspace_images` 才能在下一轮把它交给视觉模型
    with SessionLocal() as db:
        row = db.get(ToolArtifact, artifacts[0]["artifact_id"])
        assert row is not None
        assert row.tool_name == DOCUMENT_TOOL_NAME
        assert row.size_bytes > 0


def test_local_image_reaches_the_vision_channel(client, agent, folder):
    """闭环：本地图片 → 产物 → `collect_workspace_images` 能读出图片。"""
    # 真的 1x1 PNG（视觉通道按魔数校验，假字节会被拒）
    (folder / "pixel.png").write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
            "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
            "00000049454e44ae426082"
        )
    )
    _ensure_document_tool(client)
    agent_url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(agent_url, json={"local_directory_access": "read"}).status_code == 200

    outcome = client.post(
        f"/api/v1/agents/{agent['id']}/tools/{DOCUMENT_TOOL_NAME}/invoke",
        json={"arguments": {"path": "pixel.png"}},
    ).json()
    assert outcome["status"] == "succeeded", outcome
    artifact_id = outcome["result"]["artifacts"][0]["artifact_id"]

    with SessionLocal() as db:
        images = collect_workspace_images(db, [artifact_id])

    assert len(images) == 1
    assert images[0].media_type == "image/png"
    assert images[0].path.endswith("pixel.png")
    assert images[0].data[:8] == b"\x89PNG\r\n\x1a\n"
