import base64

import pytest


def _attachment(name, content):
    return {"filename": name, "data_base64": base64.b64encode(content).decode("ascii")}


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


@pytest.mark.parametrize(("attachment", "status"), [
    ({"filename": "notes.txt", "data_base64": "!!"}, 422),
    (_attachment("image.png", b"image"), 415),
    (_attachment("long.txt", b"x" * 12001), 422),
])
def test_attachment_errors_precede_stream_and_persistence(client, conversation, attachment, status):
    path = f"/api/v1/conversations/{conversation['id']}/messages"
    response = client.post(f"{path}/stream", json={"content": "hi", "attachments": [attachment]})
    assert response.status_code == status
    assert response.json()["error"]["message"]
    assert client.get(path).json()["total"] == 0
