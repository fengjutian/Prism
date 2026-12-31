import asyncio
import base64
from io import BytesIO

import pytest
from docx import Document
from sqlalchemy import select

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Run, ToolArtifact, ToolInvocation
from app.services.conversations.upload_refs import check_report_source, match_upload, upload_hint
from app.services.tooling.office.local import local_files
from app.services.tooling.workspace import local_directory


def test_uploaded_word_roundtrip(client, conversation):
    doc = Document()
    doc.add_paragraph("Original review")
    stream = BytesIO()
    doc.save(stream)
    cid = conversation["id"]
    attachment = {"filename": "review.docx", "data_base64": base64.b64encode(stream.getvalue()).decode()}
    response = client.post(
        f"/api/v1/conversations/{cid}/messages/stream",
        json={"content": "Review", "attachments": [attachment]},
    )
    assert response.status_code == 200
    with SessionLocal() as db:
        source = db.scalars(select(ToolArtifact).where(ToolArtifact.tool_name == "upload")).one()
        run = db.get(Run, source.run_id)
        assert run is not None
        assert source.id in upload_hint(db, cid, run.id)
        assert not upload_hint(db, "elsewhere", run.id)
        assert match_upload(db, "elsewhere", source.path) is None
        assert match_upload(db, cid, "../review.docx") is None
        for path in ("review.docx", "./review.docx"):
            read = asyncio.run(local_files.execute(db, "call", run.id, "word.read", {"path": path}, None))
            assert "Original review" in str(read)
        for ref, status in [(source.id, "failed"), ("another", "succeeded")]:
            db.add(
                ToolInvocation(run_id=run.id, tool_name="word.read", arguments={"artifact_id": ref}, status=status)
            )
            db.flush()
        with pytest.raises(AppError, match="原件读取失败"):
            asyncio.run(local_files.execute(db, "call", run.id, "word.create_report", {}, None))
        db.add(
            ToolInvocation(
                run_id=run.id, tool_name="word.read", arguments={"path": source.path}, status="succeeded"
            )
        )
        db.flush()
        check_report_source(db, run)
        db.add(
            ToolArtifact(
                invocation_id="second",
                run_id=run.id,
                conversation_id=cid,
                tool_name="upload",
                path=source.path,
                size_bytes=source.size_bytes,
                sha256=source.sha256,
            )
        )
        db.flush()
        with pytest.raises(AppError, match="同名"):
            match_upload(db, cid, source.path)


def test_local_document_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(local_directory, "_directory_snapshot", lambda **kw: (tmp_path, "grant"))
    monkeypatch.setattr(local_directory, "MAX_DOCUMENT_BYTES", 1)
    (tmp_path / "large.docx").write_bytes(b"xx")
    for path, status in [("missing.docx", 404), ("../escape.docx", 422), ("large.docx", 413)]:
        with pytest.raises(AppError) as error:
            local_directory.read_local_bytes(path, grant_key="grant")
        assert error.value.status_code == status
