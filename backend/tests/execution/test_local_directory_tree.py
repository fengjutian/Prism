"""授权目录的只读树工具：ls / glob / grep（移植自 deepagents）。

重点不是「能列出来」，而是**边界**：符号链接、`..`、二进制、超大文件、上限。
"""

from __future__ import annotations

import json
import os

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent
from app.services.agents.runtime import agent_runtime
from app.services.agents.tools.run_tools import apply_tool_search, available_tool_specs, directory_messages
from app.services.model_providers.model_gateway import ModelReply, ToolCall
from app.services.tooling.workspace.directory_tree import (
    GLOB_TOOL_NAME,
    GREP_TOOL_NAME,
    LIST_TOOL_NAME,
    ensure_local_directory_tree_tools,
    glob_local_directory,
    grep_local_directory,
    list_local_directory,
)
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "App.tsx").write_text("export const app = 1;\n", encoding="utf-8")
    (root / "src" / "main.tsx").write_text("createBrowserRouter([\n  { path: '/' },\n]);\n", encoding="utf-8")
    (root / "docs" / "readme.md").write_text("# 标题\ncreateBrowserRouter 的用法\n", encoding="utf-8")
    (root / "blob.bin").write_bytes(b"\x00\x01binary")
    config = tmp_path / "local-directory.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    return root


def test_default_artifact_directory_survives_work_directory_revocation(agent, folder, monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", r"C:\.prism")
    messages = [{"role": "user", "content": "可访问哪些目录？"}]
    names = ["artifact.files", LIST_TOOL_NAME]
    with SessionLocal() as db:
        row = db.get(Agent, agent["id"])
        row.local_directory_access = "read"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        db.flush()
        prompt = directory_messages(db, row.id, messages, names)[0]["content"]
        assert json.dumps(str(folder), ensure_ascii=False) in prompt
        assert json.dumps(settings.artifact_dir) in prompt

        row.local_directory_access = "deny"
        row.local_directory_grant_key = None
        db.flush()
        prompt = directory_messages(db, row.id, messages, names)[0]["content"]
        assert json.dumps(settings.artifact_dir) in prompt
        assert "artifact.files" in prompt and "本会话" in prompt
        assert str(folder.name) not in prompt and LIST_TOOL_NAME not in prompt
        assert directory_messages(db, row.id, messages, [LIST_TOOL_NAME]) is messages

        monkeypatch.setattr(settings, "artifact_dir", r"D:\产物")
        prompt = directory_messages(db, row.id, messages, ["artifact.files"])[0]["content"]
        assert "产物" in prompt and ".prism" not in prompt
        assert json.dumps(settings.artifact_dir, ensure_ascii=False) in prompt
        monkeypatch.setattr(settings, "storage_backend", "s3")
        assert directory_messages(db, row.id, messages, names) is messages


def test_list_root_lists_directories_and_files(folder):
    result = list_local_directory({"path": ".", "depth": 1})

    names = {entry["name"] for entry in result["entries"]}
    assert {"src", "docs", "blob.bin"} <= names
    assert result["count"] == len(result["entries"])
    assert result["truncated"] is False


def test_directory_hint_tracks_grant_and_offered_tools(agent, folder, monkeypatch):
    messages = [{"role": "system", "content": "original"}, {"role": "user", "content": "files?"}]
    with SessionLocal() as db:
        row = db.get(Agent, agent["id"])
        ensure_local_directory_tree_tools(db)
        row.local_directory_access = "read"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        row.tool_names = [LIST_TOOL_NAME, GLOB_TOOL_NAME]
        db.flush()
        specs = available_tool_specs(db, agent=row)
        monkeypatch.setattr(settings, "tool_search_enabled", True)
        monkeypatch.setattr(settings, "tool_search_min_tools", 1)
        _, names, deferred = apply_tool_search(specs=specs, bound_names=set())
        assert set(names) == {LIST_TOOL_NAME, GLOB_TOOL_NAME}
        assert not deferred
        prompt = directory_messages(db, row.id, messages, names)[0]["content"]
        assert json.dumps(str(folder), ensure_ascii=False) in prompt
        assert 'local_directory.list 列目录 {"path":".","depth":1}' in prompt
        assert GLOB_TOOL_NAME in prompt and GREP_TOOL_NAME not in prompt
        assert messages[0]["content"] == "original"
        assert directory_messages(db, row.id, messages, []) is messages
        assert LIST_TOOL_NAME not in directory_messages(db, row.id, messages, [GLOB_TOOL_NAME])[0]["content"]
        row.local_directory_grant_key = "expired"
        db.flush()
        assert directory_messages(db, row.id, messages, names) is messages


def test_directory_list_reaches_model_and_runs_in_granted_folder(client, agent, conversation, folder, monkeypatch):
    with SessionLocal() as db:
        ensure_local_directory_tree_tools(db)
        row = db.get(Agent, agent["id"])
        row.local_directory_access = "read"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        row.directory_guard_enabled = True
        db.commit()

    requests = []

    class Scripted:
        async def generate(self, *, model, messages, tools=None):
            requests.append((list(messages), tools))
            if len(requests) == 1:
                call = ToolCall(id="dir1", name=LIST_TOOL_NAME, arguments={"path": ".", "depth": 1})
                return ModelReply(text="", tool_calls=(call,))
            return ModelReply(text="完成")

    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: Scripted())
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "本项目有哪些文件？"}
    )
    assert response.is_success, response.text
    first, tools = requests[0]
    assert LIST_TOOL_NAME in {tool["function"]["name"] for tool in tools}
    assert "优先直接调用 local_directory.list" in first[0]["content"]
    second, _ = requests[1]
    assert second[0]["content"].count("当前授权工作目录") == 1
    assert "blob.bin" in second[-1]["content"]


def test_list_depth_walks_into_subdirectories(folder):
    result = list_local_directory({"path": "src", "depth": 2})
    paths = {entry["path"] for entry in result["entries"]}

    assert "src/App.tsx" in paths
    assert "src/main.tsx" in paths


def test_list_rejects_parent_escape(folder):
    with pytest.raises(AppError) as exc:
        list_local_directory({"path": "../outside"})
    assert exc.value.code == "validation_error"


def test_list_skips_symlinks(folder, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = folder / "leak.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不允许创建符号链接")

    result = list_local_directory({"path": ".", "depth": 1})
    assert "leak.txt" not in {entry["name"] for entry in result["entries"]}


def test_glob_finds_by_pattern(folder):
    result = glob_local_directory({"pattern": "**/*.tsx"})

    assert sorted(result["matches"]) == ["src/App.tsx", "src/main.tsx"]
    assert result["count"] == 2


def test_glob_rejects_absolute_pattern(folder):
    with pytest.raises(AppError) as exc:
        glob_local_directory({"pattern": "/etc/*"})
    assert exc.value.code == "validation_error"


def test_glob_respects_limit(folder):
    result = glob_local_directory({"pattern": "**/*", "limit": 1})
    assert result["count"] == 1
    assert result["truncated"] is True


def test_grep_returns_path_line_and_text(folder):
    result = grep_local_directory({"pattern": "createBrowserRouter", "glob": "*.tsx"})

    assert result["count"] == 1
    match = result["matches"][0]
    assert match["path"] == "src/main.tsx"
    assert match["line"] == 1
    assert "createBrowserRouter" in match["text"]


def test_grep_skips_binary_files(folder):
    result = grep_local_directory({"pattern": "binary"})
    assert all(match["path"] != "blob.bin" for match in result["matches"])


def test_grep_rejects_invalid_regex(folder):
    with pytest.raises(AppError) as exc:
        grep_local_directory({"pattern": "([unclosed"})
    assert exc.value.code == "validation_error"


def test_tools_are_not_registered_without_configured_directory(client, monkeypatch):
    monkeypatch.setattr(settings, "local_directory_config_file", "")
    with SessionLocal() as db:
        assert ensure_local_directory_tree_tools(db) == []


def test_tools_register_when_directory_is_configured(client, folder):
    with SessionLocal() as db:
        registered = ensure_local_directory_tree_tools(db)
        db.commit()

    assert set(registered) == {
        LIST_TOOL_NAME,
        GLOB_TOOL_NAME,
        GREP_TOOL_NAME,
        "code.symbols",
        "code.definition",
        "code.references",
        "code.syntax_check",
    }

    with SessionLocal() as db:
        assert ensure_local_directory_tree_tools(db) == []
