def test_canvas_versions(client, conversation):
    path = "/api/v1/conversations/" + conversation["id"] + "/canvas"
    assert client.get(path).json() == {"revision": 0, "files": []}
    files = [{"name": "file.md", "text": "old"}, {"name": "test.html", "text": "html"}]
    body = {"revision": 0, "files": files}
    assert client.put(path, json=body).json() == dict(body, revision=1)
    assert client.put(path, json=body).status_code == 409
    files[0]["text"] = "new"
    body["revision"] = 1
    assert client.put(path, json=body).status_code == 200
    assert client.put(path, json={"revision": 1, "files": []}).status_code == 409
    assert client.get(path).json() == dict(body, revision=2)
    assert client.put(path, json={"revision": 2, "files": [files[0], files[0]]}).status_code == 422
    assert client.get("/api/v1/conversations/missing/canvas").status_code == 404
