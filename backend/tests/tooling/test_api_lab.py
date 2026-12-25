import json
from http.client import HTTPConnection
from urllib.parse import urlsplit

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.tooling import api_examples as ex
from app.services.tooling import api_lab
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.fixture
def lab(tmp_path, monkeypatch):
    base = tmp_path / "project"
    base.mkdir()
    config = tmp_path / "root.txt"
    config.write_text(str(base), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    (base / "data.json").write_text(
        json.dumps(
            {
                "GET /a/{id} 200 application/json": {"a/b": {"x~y": [False]}},
                "GET /a/new 201 application/json": {"exact": True},
            }
        )
    )
    grant = local_directory_grant_key("A")

    def run(name, owner="A", **args):
        return api_lab.execute(owner, grant, "api." + name, args)

    start = run("mock_start", path="data.json")
    try:
        yield run, start, config
    finally:
        if "A" in api_lab._running:
            api_lab._running["A"].stop()


def http(url, suffix, host=None):
    parts = urlsplit(url)
    conn = HTTPConnection(parts.hostname, parts.port, timeout=2)
    try:
        conn.request("GET", parts.path + suffix, headers={"Host": host} if host else {})
        with conn.getresponse() as response:
            return response.status, json.loads(response.read())
    finally:
        conn.close()


def test_loopback_scope(lab):
    run, start, _ = lab
    url = start["base_url"]
    assert urlsplit(url).hostname == "127.0.0.1"
    assert http(url, "/a/new") == (201, {"exact": True})
    assert http(url, "/a/new", "example.invalid")[0] == 404
    assert http(url.rsplit("/", 1)[0], "/a/new")[0] == 404
    assert not run("mock_status", owner="B")["running"]
    with pytest.raises(AppError):
        run("mock_stop", owner="B", service_id=start["service_id"])
    assert run(
        "assert_response",
        service_id=start["service_id"],
        method="GET",
        route="/a/1",
        expected_status=200,
        pointer="/a~1b/x~0y/0",
        expected=False,
    )["passed"]
    assert not run(
        "assert_response",
        service_id=start["service_id"],
        method="GET",
        route="/a/1",
        expected_status=200,
        pointer="/a~1b/x~0y/0",
        expected=0,
    )["passed"]


def test_revocation(lab, tmp_path):
    run, start, config = lab
    config.write_text(str(tmp_path), encoding="utf8")
    assert http(start["base_url"], "/a/new")[0] == 410
    with pytest.raises(AppError):
        run("mock_status")


def test_expiry(tmp_path, monkeypatch):
    config = tmp_path / "root.txt"
    config.write_text(str(tmp_path), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(api_lab, "_TTL", 0.2)
    server = api_lab._launch({}, local_directory_grant_key("A"))
    server.worker.join(timeout=3)
    assert server.closed.is_set() and not server.worker.is_alive()
    assert server.socket.fileno() == -1


@pytest.mark.parametrize("path", ["/../x", "//other", "/x#x", "https://example.test", "/x%2Fy", "/a\r\nHost:x"])
def test_bad_route(path):
    with pytest.raises(ValueError):
        ex.check_request({"method": "GET", "route": path})


def test_no_external_refs():
    with pytest.raises(ValueError):
        ex._schema({}, {"$ref": "https://example.test"})
    ref = {"$ref": "#/components/schemas/loop"}
    with pytest.raises(ValueError):
        ex._schema({"components": {"schemas": {"loop": ref}}}, ref)


def test_duplicate_and_large():
    with pytest.raises(ValueError):
        ex.examples({"GET /a/{id} 200 application/json": 1, "GET /a/{n} 200 application/json": 2}, "mock_start")
    with pytest.raises(ValueError):
        ex.examples({"GET /a 200 application/json": "a" * 65537}, "mock_start")


def test_examples_and_templates():
    response = {
        "content": {
            "application/json": {
                "examples": {"first": {"value": [1]}},
                "schema": {"type": "array", "items": {"type": "integer"}},
            }
        }
    }
    doc = {"openapi": "3.1.0", "paths": {"/widgets/{id}": {"get": {"responses": {"200": response}}}}}
    assert ex.examples(doc, "example_check") == {"issues": [], "checked": 1}
    assert json.loads(ex.examples(doc, "test_template")[1])[0]["route"] == "/widgets/1"
