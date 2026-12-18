"""存储后端协议与本地实现。

**验收口径是「行为不变」**：同样的路径布局、同样的文件字节、同样的 sha256、
同样的越界拒绝。所以这里既测新协议本身，也拿改造前的算法当参照物逐字节对比。
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import Run, Skill, ToolArtifact
from app.services.artifacts.service import (
    ArtifactStore,
    CollectedArtifact,
    artifact_root,
    safe_relative_path,
    stored_path,
)
from app.services.skills_catalog.skill_package import installed_resource_files, remove_package_files
from app.services.storage import (
    LocalStorageBackend,
    StorageBackend,
    StorageKeyError,
    available_storage_backends,
    get_storage_backend,
    register_storage_backend,
)
from app.services.storage import registry as storage_registry
from app.services.storage.keys import safe_relative_path as storage_safe_relative_path


@pytest.fixture
def backend(tmp_path: Path) -> LocalStorageBackend:
    return LocalStorageBackend(tmp_path / "store")


# ---------------------------------------------------------------------------
# 协议自洽
# ---------------------------------------------------------------------------


def test_local_backend_satisfies_the_protocol(backend: LocalStorageBackend):
    assert isinstance(backend, StorageBackend)


def test_write_then_read_is_byte_identical(backend: LocalStorageBackend):
    backend.write_bytes("a/b/c.txt", b"hello")
    assert backend.read_bytes("a/b/c.txt") == b"hello"


def test_write_from_copies_content(backend: LocalStorageBackend, tmp_path: Path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"\x00\x01\x02")
    backend.write_from("copy/source.bin", source)
    assert backend.read_bytes("copy/source.bin") == b"\x00\x01\x02"


def test_exists_reflects_write_and_delete(backend: LocalStorageBackend):
    assert backend.exists("a.txt") is False
    backend.write_bytes("a.txt", b"x")
    assert backend.exists("a.txt") is True
    backend.delete("a.txt")
    assert backend.exists("a.txt") is False
    backend.delete("a.txt")  # 本来就没有，也不算失败


def test_list_keys_is_recursive(backend: LocalStorageBackend):
    backend.write_bytes("root.txt", b"1")
    backend.write_bytes("sub/dir/leaf.txt", b"2")
    backend.write_bytes("other/skip.txt", b"3")
    assert backend.list_keys() == ["other/skip.txt", "root.txt", "sub/dir/leaf.txt"]
    assert backend.list_keys("sub") == ["sub/dir/leaf.txt"]
    assert backend.list_keys("sub/dir") == ["sub/dir/leaf.txt"]
    assert backend.list_keys("nothing/here") == []


def test_delete_prefix_removes_the_whole_subtree(backend: LocalStorageBackend):
    backend.write_bytes("skills/t/a.md", b"1")
    backend.write_bytes("skills/t/nested/b.md", b"2")
    backend.write_bytes("skills/other/c.md", b"3")
    backend.delete_prefix("skills/t")
    assert backend.list_keys() == ["skills/other/c.md"]


def test_delete_prefix_of_missing_path_is_a_noop(backend: LocalStorageBackend):
    backend.delete_prefix("not/there")
    assert backend.list_keys() == []


# ---------------------------------------------------------------------------
# key 安全
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "/etc/passwd",  # 绝对路径
        "/",
        "..",  # 上一级
        "../etc/passwd",
        "a/../../etc/passwd",
        "C:\\windows\\system32",  # Windows 盘符
        "C:/windows/system32",
        "",  # 空串
        "   ",
        "a" * 401,  # 超长（上限 400）
    ],
)
def test_unsafe_keys_are_rejected(backend: LocalStorageBackend, key: str):
    with pytest.raises(StorageKeyError):
        backend.write_bytes(key, b"x")
    with pytest.raises(StorageKeyError):
        backend.materialize(key)
    if key:  # 空前缀在 list_keys 里是合法的（「列出全部」）
        with pytest.raises(StorageKeyError):
            backend.list_keys(key)


def test_unsafe_keys_do_not_write_anything(backend: LocalStorageBackend):
    with pytest.raises(StorageKeyError):
        backend.write_bytes("../escape.txt", b"x")
    assert not (backend.root_path().parent / "escape.txt").exists()
    assert backend.list_keys() == []


def test_safe_relative_path_behavior_is_unchanged():
    """搬家之后 `safe_relative_path` 的既有行为一条都不能变。"""
    assert safe_relative_path is storage_safe_relative_path
    assert safe_relative_path("a/b.txt") == "a/b.txt"
    assert safe_relative_path("a\\b.txt") == "a/b.txt"
    assert safe_relative_path("./a/b.txt") == "a/b.txt"
    assert safe_relative_path("/a/b.txt") == "a/b.txt"
    for raw in [
        "",
        "   ",
        ".",
        "./",
        "..",
        "../etc/passwd",
        "a/../../etc/passwd",
        "C:/windows/system32",
    ]:
        assert safe_relative_path(raw) is None


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


class _DummyBackend:
    """只满足协议形状的后端，用来验证注册表确实按名字取。"""

    def write_bytes(self, key: str, data: bytes) -> None: ...

    def write_from(self, key: str, source: Path) -> None: ...

    def read_bytes(self, key: str) -> bytes:
        return b""

    def exists(self, key: str) -> bool:
        return False

    def delete(self, key: str) -> None: ...

    def list_keys(self, prefix: str = "") -> list[str]:
        return []

    def delete_prefix(self, prefix: str) -> None: ...

    def materialize(self, key: str) -> Path:
        return Path(key)

    def root_path(self) -> Path | None:
        return None


def test_registered_backend_is_used(monkeypatch: pytest.MonkeyPatch):
    register_storage_backend("dummy", _DummyBackend)
    try:
        monkeypatch.setattr(settings, "storage_backend", "dummy")
        assert isinstance(get_storage_backend(), _DummyBackend)
        assert "dummy" in available_storage_backends()
    finally:
        storage_registry._FACTORIES.pop("dummy", None)


def test_local_backend_is_registered_at_startup():
    assert "local" in available_storage_backends()


def test_unknown_backend_raises_app_error(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "storage_backend", "no-such-backend")
    with pytest.raises(AppError) as excinfo:
        get_storage_backend()
    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR
    assert "local" in excinfo.value.message


def test_backend_follows_settings_immediately(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """惰性：配置一改，`get_storage_backend()` 立刻跟着变。"""
    first = tmp_path / "one"
    second = tmp_path / "two"
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", str(first))
    assert get_storage_backend().root_path() == first.resolve()
    monkeypatch.setattr(settings, "artifact_dir", str(second))
    assert get_storage_backend().root_path() == second.resolve()


# ---------------------------------------------------------------------------
# 逐字节不变
# ---------------------------------------------------------------------------


def test_write_from_matches_the_pre_refactor_algorithm(tmp_path: Path):
    """后端写出来的文件与「改造前的算法」逐字节一致。

    改造前的算法：拼路径 → resolve() → 建父目录 → shutil.copyfile。
    这里把它原样写一遍当参照物，比对路径、字节与 sha256。
    """
    root = tmp_path / "store"
    backend = LocalStorageBackend(root)
    source = tmp_path / "source.bin"
    payload = bytes(range(256)) * 8
    source.write_bytes(payload)

    key = "tenant/invocation/data.bin"
    backend.write_from(key, source)

    # 改造前的写法：自己拼路径、自己建目录、自己 copyfile。
    old_root = (root / "tenant" / "invocation").resolve()
    old_target = (old_root / "data.bin").resolve()
    old_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, old_target)

    written = backend.materialize(key)
    assert written == old_target
    assert written.read_bytes() == old_target.read_bytes()
    assert hashlib.sha256(written.read_bytes()).hexdigest() == (
        hashlib.sha256(old_target.read_bytes()).hexdigest()
    )


def test_write_from_keeps_copyfile_semantics(tmp_path: Path):
    """只复制内容，不复制权限位——与 `shutil.copyfile` 同一套语义。"""
    root = tmp_path / "store"
    backend = LocalStorageBackend(root)
    source = tmp_path / "source.bin"
    source.write_bytes(b"payload")
    reference = tmp_path / "reference.bin"
    shutil.copyfile(source, reference)

    backend.write_from("copy/source.bin", source)
    written = backend.materialize("copy/source.bin")

    assert written.read_bytes() == reference.read_bytes()
    assert written.stat().st_mode == reference.stat().st_mode


# ---------------------------------------------------------------------------
# 产物链路回归
# ---------------------------------------------------------------------------


def test_persist_uses_agent_and_conversation_folders(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    artifact_dir = tmp_path / "artifacts"
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", str(artifact_dir))

    source = tmp_path / "output" / "report.txt"
    source.parent.mkdir(parents=True, exist_ok=True)
    payload = b"hello artifact"
    source.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()

    collected = CollectedArtifact(
        relative_path="sub/report.txt",
        source=source,
        size=len(payload),
        sha256=sha,
    )

    with SessionLocal() as db:
        db.add(
            Run(
                id="run-1",
                agent_id="agent-1",
                conversation_id="conv-1",
                status="running",
            )
        )
        db.flush()
        rows = ArtifactStore(db).persist(
            invocation_id="inv-1",
            run_id="run-1",
            tool_name="demo",
            artifacts=[collected],
        )
        db.commit()
        assert len(rows) == 1
        artifact_id = rows[0].id

    expected = (
        artifact_root()
        / "default"
        / "agents"
        / "agent-1"
        / "conv-1"
        / "inv-1"
        / "sub"
        / "report.txt"
    )
    assert expected.is_file()
    assert expected.read_bytes() == payload
    assert hashlib.sha256(expected.read_bytes()).hexdigest() == sha

    with SessionLocal() as db:
        row = db.get(ToolArtifact, artifact_id)
        assert row is not None
        assert row.agent_id == "agent-1"
        assert row.conversation_id == "conv-1"
        assert stored_path(row) == expected.resolve()


def test_stored_path_keeps_legacy_layout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    artifact_dir = tmp_path / "artifacts"
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", str(artifact_dir))
    expected = artifact_root() / "default" / "inv-old" / "report.txt"
    expected.parent.mkdir(parents=True, exist_ok=True)
    expected.write_text("legacy", encoding="utf-8")

    artifact = ToolArtifact(
        tenant_id="default",
        invocation_id="inv-old",
        run_id="run-old",
        conversation_id=None,
        tool_name="demo",
        path="report.txt",
        size_bytes=6,
        sha256="0" * 64,
    )
    assert stored_path(artifact) == expected.resolve()


def test_skill_resources_go_through_the_backend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    artifact_dir = tmp_path / "artifacts"
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", str(artifact_dir))

    relative = "skills/default/report-writer"
    get_storage_backend().write_bytes(f"{relative}/templates/outline.md", "# 提纲\n".encode())

    skill = Skill(name="report-writer", package_dir=relative)
    assert installed_resource_files(skill) == ["templates/outline.md"]
    assert (artifact_root() / relative / "templates" / "outline.md").is_file()

    remove_package_files(relative)
    assert not (artifact_root() / relative).exists()
    assert installed_resource_files(skill) == []
