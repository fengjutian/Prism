import os

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.tooling.local_directory import read_local_file


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    config = tmp_path / "local-directory.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    return root


def test_reads_text_from_selected_directory(folder):
    (folder / "docs").mkdir()
    (folder / "docs" / "note.md").write_text("你好", encoding="utf-8")
    assert read_local_file({"path": "docs/note.md"})["text"] == "你好"


@pytest.mark.parametrize("path", ["../outside.txt", r"..\outside.txt", "/outside.txt", "C:/outside.txt", "file.txt:stream", "NUL.txt"])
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
