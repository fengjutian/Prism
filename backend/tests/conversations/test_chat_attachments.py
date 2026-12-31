import base64
import hashlib
import json
from io import BytesIO

import httpx
import pytest
from docx import Document
from sqlalchemy import select

from app.core.config import settings
from app.core.model_capabilities import ModelCapabilities
from app.db.session import SessionLocal
from app.models.entities import Conversation, MessageAttachment, Run, ToolArtifact
from app.services.agents.runtime import agent_runtime
from app.services.artifacts.service import artifact_storage_key
from app.services.model_providers.model_gateway import OpenAICompatibleProvider
from app.services.storage import get_storage_backend

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aF9sAAAAASUVORK5CYII="


@pytest.mark.parametrize("suffix", ["", "/stream"])
def test_word_request_delivers_download_without_office_tool(client, conversation, suffix):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    response = client.post(path + suffix, json={"content": "写一份南京调研报告，交付Word"})
    assert response.status_code == 200, response.text
    reply = client.get(path).json()["items"][-1]
    download_path = f"{path}/{reply['id']}/word"
    assert reply["content"].endswith(f"[下载 Word 文档]({download_path})")
    download = client.get(download_path)
    assert download.status_code == 200, download.text
    document = Document(BytesIO(download.content))
    assert any(paragraph.text for paragraph in document.paragraphs)
    assert all("下载 Word 文档" not in paragraph.text for paragraph in document.paragraphs)


def _attachment(name, content):
    return {"filename": name, "data_base64": base64.b64encode(content).decode("ascii")}


@pytest.mark.parametrize("suffix", ["", "/stream"])
def test_chat_artifacts_are_validated_against_conversation(client, conversation, suffix):
    conversation_id = conversation["id"]
    with SessionLocal() as db:
        tenant_id = db.get(Conversation, conversation_id).tenant_id
        for label, source in [("selected", conversation_id), ("other", "another-conversation")]:
            run_id = f"run_{label}"
            db.add(Run(id=run_id, tenant_id=tenant_id, conversation_id=source))
            db.add(
                ToolArtifact(
                    id=label,
                    tenant_id=tenant_id,
                    invocation_id=label,
                    run_id=run_id,
                    tool_name="office.exec",
                    path="report.txt",
                    size_bytes=0,
                    sha256="0" * 64,
                )
            )
        db.commit()
    path = f"/api/v1/conversations/{conversation_id}/messages"
    rejected = client.post(path + suffix, json={"content": "", "artifact_ids": ["other"]})
    assert rejected.status_code == 404, rejected.text
    accepted = client.post(path + suffix, json={"content": "", "artifact_ids": ["selected"]})
    assert accepted.status_code in (200, 201), accepted.text
    messages = client.get(path).json()["items"]
    assert len(messages) == 2
    assert '{"artifact_id": "selected", "path": "report.txt"}' in messages[0]["content"]


@pytest.mark.parametrize("suffix", ["", "/stream"])
def test_attachment_only_is_processed_and_persisted(client, conversation, suffix):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    response = client.post(
        path + suffix,
        json={"content": "", "attachments": [_attachment("notes.html", b"<p>Budget</p>")]},
    )
    assert response.status_code in (200, 201), response.text
    items = client.get(path).json()["items"]
    assert len(items) == 2
    assert items[0]["content"] == "[Attachment: notes.html]\nBudget\n[/Attachment]"
    assert "Budget" in items[1]["content"]


def test_word_studio_docx_starts_stream_and_preserves_upload(client, conversation):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    doc = Document()
    doc.add_paragraph("客服助手试点上线评审纪要")
    buffer = BytesIO()
    doc.save(buffer)
    data = buffer.getvalue()
    response = client.post(
        path + "/stream",
        json={"content": "请阅读附件", "attachments": [_attachment("word-apply_theme.docx", data)]},
    )
    assert response.status_code == 200, response.text
    messages = client.get(path).json()["items"]
    assert len(messages) == 2
    assert "客服助手试点上线评审纪要" in messages[0]["content"]
    with SessionLocal() as db:
        upload = db.scalars(select(ToolArtifact).where(ToolArtifact.tool_name == "upload")).one()
        assert upload.sha256 == hashlib.sha256(data).hexdigest()


def test_attachment_is_registered_as_upload_artifact(client, conversation):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    data = b"<p>Budget</p>"
    response = client.post(
        path,
        json={"content": "", "attachments": [_attachment("notes.html", data)]},
    )
    assert response.status_code in (200, 201), response.text
    with SessionLocal() as db:
        artifact = db.scalars(select(ToolArtifact).where(ToolArtifact.tool_name == "upload")).one()
        assert artifact.path == "notes.html"
        assert artifact.size_bytes == len(data)
        assert artifact.sha256 == hashlib.sha256(data).hexdigest()
        key = artifact_storage_key(artifact)
        assert key is not None
        assert get_storage_backend().read_bytes(key) == data


@pytest.mark.parametrize("suffix", ["", "/stream"])
def test_attachment_original_is_retained_and_downloadable(client, conversation, suffix):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    data = b"<p>Budget</p>"
    response = client.post(
        path + suffix,
        json={"content": "", "attachments": [_attachment("notes.html", data)]},
    )
    assert response.status_code in (200, 201), response.text
    user_message = client.get(path).json()["items"][0]
    assert user_message["attachments"] == [
        {
            "id": user_message["attachments"][0]["id"],
            "filename": "notes.html",
            "bytes": len(data),
            "chars": len("Budget"),
            "content_type": "text/html",
            "has_original": True,
        }
    ]

    with SessionLocal() as db:
        row = db.scalars(select(MessageAttachment).where(MessageAttachment.message_id == user_message["id"])).one()
        assert row.filename == "notes.html"
        assert row.original_key
        assert row.original_sha256 == hashlib.sha256(data).hexdigest()
        assert row.content_type == "text/html"
        attachment_id = row.id

    download = client.get(f"{path}/{user_message['id']}/attachments/{attachment_id}")
    assert download.status_code == 200, download.text
    assert download.content == data
    assert download.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize(
    ("attachment", "status"),
    [
        ({"filename": "notes.txt", "data_base64": "!!"}, 422),
        (_attachment("image.png", b"image"), 415),
        (_attachment("long.txt", b"x" * 12001), 422),
    ],
)
def test_attachment_errors_precede_stream_and_persistence(client, conversation, attachment, status):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    response = client.post(f"{path}/stream", json={"content": "hi", "attachments": [attachment]})
    assert response.status_code == status
    assert response.json()["error"]["message"]
    assert client.get(path).json()["total"] == 0


@pytest.mark.parametrize("suffix", ["", "/stream"])
def test_image_reaches_vision_provider_without_persisting_bytes(client, conversation, agent, monkeypatch, suffix):
    monkeypatch.setattr(settings, "model_provider", "openai_compatible")
    monkeypatch.setattr(settings, "model_api_key", "test-key")
    monkeypatch.setattr(settings, "model_capabilities", {agent["model"]: ModelCapabilities(vision=True)})
    captured = []

    def upstream(request):
        captured.append(json.loads(request.content)["messages"][-1])
        return httpx.Response(200, json={"choices": [{"message": {"content": "A pixel."}}]})

    provider = OpenAICompatibleProvider(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    response = client.post(
        path + suffix,
        json={
            "content": "Describe this",
            "attachments": [{"filename": "pixel.png", "data_base64": PNG}],
        },
    )
    assert response.is_success, response.text
    assert captured == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "[Image: pixel.png]\n\nDescribe this"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG}"}},
            ],
        }
    ]
    items = client.get(path).json()["items"]
    assert items[0]["content"] == "[Image: pixel.png]\n\nDescribe this"
    assert items[1]["content"] == "A pixel."


def test_image_on_text_only_model_is_rejected_before_sse(client, conversation):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    response = client.post(
        path + "/stream",
        json={
            "content": "",
            "attachments": [{"filename": "pixel.png", "data_base64": PNG}],
        },
    )
    assert response.status_code == 422
    assert client.get(path).json()["total"] == 0
