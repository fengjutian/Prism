"""跨知识库移动文档与文件夹。"""

from __future__ import annotations

from app.db.session import SessionLocal
from app.models.entities import KnowledgeBase


def _create_base(client, name: str) -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _add_doc(client, base_id: str, *, name: str, folder_path: str = "", content: str = "预算管理原则") -> dict:
    response = client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents",
        json={"name": name, "folder_path": folder_path, "content": content},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_move_document_between_bases_moves_chunks_and_search(client):
    source = _create_base(client, "源库")
    target = _create_base(client, "目标库")
    document = _add_doc(client, source["id"], name="预算手册", folder_path="docs")

    response = client.post(
        f"/api/v1/knowledge-bases/{source['id']}/documents/{document['id']}/move",
        json={"target_base_id": target["id"], "folder_path": "inbox"},
    )
    assert response.status_code == 200, response.text
    moved = response.json()
    assert moved["knowledge_base_id"] == target["id"]
    assert moved["folder_path"] == "inbox"
    assert moved["id"] == document["id"]

    source_docs = client.get(f"/api/v1/knowledge-bases/{source['id']}/documents").json()
    target_docs = client.get(f"/api/v1/knowledge-bases/{target['id']}/documents").json()
    assert source_docs["total"] == 0
    assert target_docs["total"] == 1
    assert target_docs["items"][0]["id"] == document["id"]
    assert target_docs["items"][0]["folder_path"] == "inbox"

    bases = {item["id"]: item for item in client.get("/api/v1/knowledge-bases").json()["items"]}
    assert bases[source["id"]]["chunk_count"] == 0
    assert bases[target["id"]]["chunk_count"] == document["chunk_count"]

    source_hits = client.post(
        f"/api/v1/knowledge-bases/{source['id']}/search", json={"query": "预算管理原则"}
    )
    target_hits = client.post(
        f"/api/v1/knowledge-bases/{target['id']}/search", json={"query": "预算管理原则"}
    )
    assert source_hits.status_code == 200
    assert source_hits.json()["count"] == 0
    assert target_hits.status_code == 200
    assert target_hits.json()["count"] >= 1
    assert target_hits.json()["hits"][0]["document_id"] == document["id"]

    folders = client.get(f"/api/v1/knowledge-bases/{target['id']}/folders").json()
    assert any(item["path"] == "inbox" for item in folders)


def test_move_document_rejects_different_embedding_models(client):
    source = _create_base(client, "源库")
    target = _create_base(client, "目标库")
    document = _add_doc(client, source["id"], name="预算手册")
    with SessionLocal() as db:
        target_row = db.get(KnowledgeBase, target["id"])
        target_row.embedding_model = "onnx:other:384"
        db.commit()

    response = client.post(
        f"/api/v1/knowledge-bases/{source['id']}/documents/{document['id']}/move",
        json={"target_base_id": target["id"]},
    )
    assert response.status_code == 409, response.text
    assert "嵌入模型" in response.json()["error"]["message"]

    assert client.get(f"/api/v1/knowledge-bases/{source['id']}/documents").json()["total"] == 1
    assert client.get(f"/api/v1/knowledge-bases/{target['id']}/documents").json()["total"] == 0


def test_move_folder_between_bases_keeps_relative_paths(client):
    source = _create_base(client, "源库")
    target = _create_base(client, "目标库")
    direct = _add_doc(client, source["id"], name="总览", folder_path="team/docs", content="团队总览")
    nested = _add_doc(
        client, source["id"], name="细则", folder_path="team/docs/sub", content="团队细则"
    )
    # 空文件夹也要跟着走。
    empty_folder = client.post(
        f"/api/v1/knowledge-bases/{source['id']}/folders", json={"folder_path": "team/docs/empty"}
    )
    assert empty_folder.status_code == 201, empty_folder.text

    response = client.post(
        f"/api/v1/knowledge-bases/{source['id']}/folders/move",
        json={
            "path": "team/docs",
            "target_base_id": target["id"],
            "target_folder_path": "archive",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target_path"] == "archive/docs"
    assert body["moved_documents"] == 2
    assert body["moved_folders"] >= 2

    source_docs = client.get(f"/api/v1/knowledge-bases/{source['id']}/documents").json()
    target_docs = {
        item["id"]: item
        for item in client.get(f"/api/v1/knowledge-bases/{target['id']}/documents").json()["items"]
    }
    assert source_docs["total"] == 0
    assert target_docs[direct["id"]]["folder_path"] == "archive/docs"
    assert target_docs[nested["id"]]["folder_path"] == "archive/docs/sub"

    def all_folders(base_id: str, folder: str = "") -> list[str]:
        items = client.get(
            f"/api/v1/knowledge-bases/{base_id}/folders", params={"folder": folder}
        ).json()
        result: list[str] = []
        for item in items:
            result.append(item["path"])
            result.extend(all_folders(base_id, item["path"]))
        return result

    paths = set(all_folders(target["id"]))
    assert {"archive", "archive/docs", "archive/docs/sub", "archive/docs/empty"} <= paths
    assert client.get(f"/api/v1/knowledge-bases/{source['id']}/folders").json() == []


def test_move_folder_rejects_target_inside_itself(client):
    base = _create_base(client, "库")
    _add_doc(client, base["id"], name="总览", folder_path="team/docs", content="团队总览")

    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/folders/move",
        json={
            "path": "team/docs",
            "target_base_id": base["id"],
            "target_folder_path": "team/docs/sub",
        },
    )
    assert response.status_code == 422, response.text
    assert "子目录" in response.json()["error"]["message"]

    docs = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents").json()["items"]
    assert docs[0]["folder_path"] == "team/docs"
