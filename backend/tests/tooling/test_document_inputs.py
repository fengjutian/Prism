import asyncio
import re
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.local import local_catalog, local_files


def test_document_schema_upgrade(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        tool = db.scalar(select(ToolDefinition).filter_by(name="ppt.info"))
        tool.enabled = False
        tool.input_schema = local_catalog._object({"path": local_catalog.FIELDS["path"]})
        db.flush()
        local_catalog.register(db)
        schema = tool.input_schema
        local_catalog.register(db)
        assert not tool.enabled and schema == tool.input_schema
        for args in [{"path": "a.pptx"}, {"artifact_id": "a"}]:
            ToolRegistry.validate_arguments(tool, args)
        for args in [{}, {"artifact_id": "a", "path": "a.pptx"}]:
            with pytest.raises(AppError):
                ToolRegistry.validate_arguments(tool, args)
        merge = db.scalar(select(ToolDefinition).filter_by(name="ppt.merge"))
        ToolRegistry.validate_arguments(merge, {"artifact_ids": ["a", "b"]})
        with pytest.raises(AppError):
            ToolRegistry.validate_arguments(merge, {"artifact_ids": ["a"]})


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        # PPT 产物的文件名是「主题_交付标签_时间戳」：主题取自首页标题，
        # 标签由交付体检的结论决定（草稿 / 正式版），时间戳精确到秒。
        # 标签**不钉死具体值**：它取决于整套交付体检在当前环境下的结论
        # （字体、locale 都会影响），钉死就又变成「本地绿、CI 红」。
        ("ppt.create_deck", r"^Title_(?:草稿|正式版)_2026-12-30_080500\.pptx$"),
        ("ppt.create", r"^Title_(?:草稿|正式版)_2026-12-30_080500\.pptx$"),
        # Word 走的是另一条命名：不带标签也不带时间戳。
        ("word.create", r"^word-create\.docx$"),
    ],
)
def test_ppt_artifact_filename(monkeypatch, tool, expected):
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 30, 8, 5)
    monkeypatch.setattr(local_files, "datetime", clock)
    persist = Mock(return_value=[SimpleNamespace(id="demo")])
    monkeypatch.setattr(ArtifactStore, "persist", persist)
    args = {"slides": [{"title": "Title", "text": "Example"}]}
    if tool == "ppt.create_deck":
        args["variants"] = 1
    elif tool == "word.create":
        args = {"title": "Title", "text": "Example"}
    result = asyncio.run(local_files.execute(None, "call", "run", tool, args, None))
    artifact = persist.call_args.kwargs["artifacts"][0]
    assert result["filename"] == artifact.relative_path == artifact.source.name
    assert re.fullmatch(expected, result["filename"]), result["filename"]


def test_document_chain(tmp_path, monkeypatch):
    files = {}

    def save(self, *, artifacts, **kwargs):
        key = str(len(files))
        file = tmp_path / (key + artifacts[0].source.suffix)
        file.write_bytes(artifacts[0].source.read_bytes())
        files[key] = file
        return [SimpleNamespace(id=key)]

    def local(path, *, grant_key):
        assert grant_key == "grant" and path == "local.pptx"
        return files["0"].read_bytes()

    def run(name, **args):
        return asyncio.run(local_files.execute(None, "call", "run", name, args, "grant"))

    monkeypatch.setattr(ArtifactStore, "persist", save)
    monkeypatch.setattr(ArtifactStore, "resolve_input", lambda self, key: files.get(key))
    monkeypatch.setattr(local_files, "read_local_bytes", local)
    monkeypatch.setattr(local_files.pro_local, "read_local_bytes", local)
    first = run("ppt.create", slides=[{"title": "Title", "text": "demo"}])["artifact_id"]
    second = run("ppt.set_notes", artifact_id=first, page=1, text="notes")["artifact_id"]
    assert run("ppt.notes", artifact_id=second, page=1)["notes"] == "notes"
    assert run("ppt.notes", artifact_id=first, page=1)["notes"] == ""
    assert "demo" in run("ppt.read", artifact_id=second, page=1)["text"]
    assert run("ppt.outline", artifact_id=second)
    assert run("ppt.info", path="local.pptx")["slides"] == 1
    for args in [{"artifact_ids": [first, second]}, {"paths": ["local.pptx", "artifact:" + second]}]:
        merged = run("ppt.merge", **args)
        assert run("ppt.info", artifact_id=merged["artifact_id"])["slides"] == 2
    with pytest.raises(AppError, match="missing"):
        run("ppt.info", artifact_id="missing")
    with pytest.raises(AppError):
        run("pdf.info", path="artifact:0.pdf")
