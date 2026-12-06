"""ONNX 模型目录：扫描、解析、删除（**不下载**）。

守住四条边界：

1. **目录即真相**：一个子目录 = 一个模型，两个文件缺一不可；
2. **名字优先于显式路径**：界面上选的模型要能压过旧环境变量；
3. **坏目录不抛错**：扫描要把问题列出来（`problems`），否则运维只会觉得
   「我明明放进去了」；
4. **正在使用的模型不许删**：删掉它，下一次检索会 424，而现场表现是
   「知识库突然检索不了」。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.knowledge_base import embeddings, onnx_catalog, onnx_embedding

_ONNX_BYTES = b"\x08\x07\x12\x04test"
_TOKENIZER = '{"version":"1.0","model":{"type":"BPE"}}'


@pytest.fixture(autouse=True)
def catalog_root(tmp_path, monkeypatch):
    root = tmp_path / "onnx-models"
    root.mkdir()
    monkeypatch.setattr(settings, "knowledge_onnx_models_dir", str(root))
    monkeypatch.setattr(settings, "knowledge_onnx_model_name", "")
    monkeypatch.setattr(settings, "knowledge_onnx_model_path", "")
    monkeypatch.setattr(settings, "knowledge_onnx_tokenizer_path", "")
    return root


def make_model(root, name: str, *, model_bytes: bytes | None = _ONNX_BYTES, tokenizer: str | None = _TOKENIZER):
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    if model_bytes is not None:
        (directory / onnx_catalog.ONNX_FILENAME).write_bytes(model_bytes)
    if tokenizer is not None:
        (directory / onnx_catalog.TOKENIZER_FILENAME).write_text(tokenizer, encoding="utf-8")
    return directory


# ---------------------------------------------------------------------------
# 1. 扫描
# ---------------------------------------------------------------------------


def test_scan_lists_models_sorted_and_reports_sizes(catalog_root):
    make_model(catalog_root, "bge-small")
    make_model(catalog_root, "e5-large")

    models = onnx_catalog.scan_models()

    assert [model.name for model in models] == ["bge-small", "e5-large"]
    assert all(model.usable for model in models)
    assert models[0].size_bytes == len(_ONNX_BYTES) + len(_TOKENIZER.encode("utf-8"))


def test_scan_marks_incomplete_directories_instead_of_raising(catalog_root):
    make_model(catalog_root, "no-tokenizer", tokenizer=None)
    make_model(catalog_root, "empty-model", model_bytes=b"")
    make_model(catalog_root, "bad.name!", model_bytes=None, tokenizer=None)
    (catalog_root / "loose-file.bin").write_bytes(b"x")

    models = {model.name: model for model in onnx_catalog.scan_models()}

    assert models["no-tokenizer"].usable is False
    assert "缺少 tokenizer.json" in "；".join(models["no-tokenizer"].problems)
    assert "空文件" in "；".join(models["empty-model"].problems)
    assert "缺少 model.onnx" in "；".join(models["bad.name!"].problems)
    assert "loose-file.bin" not in models  # 根目录下的零散文件不猜


def test_scan_returns_empty_when_root_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_onnx_models_dir", str(tmp_path / "nope"))
    assert onnx_catalog.scan_models() == []


def test_scan_marks_the_active_model(catalog_root, monkeypatch):
    make_model(catalog_root, "bge-small")
    make_model(catalog_root, "e5-large")
    monkeypatch.setattr(settings, "knowledge_onnx_model_name", "e5-large")

    models = {model.name: model for model in onnx_catalog.scan_models()}

    assert models["e5-large"].active is True
    assert models["bge-small"].active is False


# ---------------------------------------------------------------------------
# 2. 解析
# ---------------------------------------------------------------------------


def test_resolve_returns_both_paths(catalog_root):
    directory = make_model(catalog_root, "bge-small")

    model_path, tokenizer_path = onnx_catalog.resolve_model("bge-small")

    assert model_path == str(directory / "model.onnx")
    assert tokenizer_path == str(directory / "tokenizer.json")


def test_resolve_rejects_unknown_model(catalog_root):
    with pytest.raises(AppError) as exc:
        onnx_catalog.resolve_model("nope")
    assert exc.value.code == ErrorCode.MODEL_NOT_CONFIGURED
    assert exc.value.status_code == 424


def test_resolve_rejects_incomplete_model(catalog_root):
    make_model(catalog_root, "half", tokenizer=None)
    with pytest.raises(AppError) as exc:
        onnx_catalog.resolve_model("half")
    assert exc.value.code == ErrorCode.MODEL_NOT_CONFIGURED


@pytest.mark.parametrize("name", ["../escape", "a/b", ".hidden", "", "-dash"])
def test_resolve_rejects_illegal_names(catalog_root, name):
    with pytest.raises(AppError) as exc:
        onnx_catalog.resolve_model(name)
    assert exc.value.status_code == 422


# ---------------------------------------------------------------------------
# 3. 当前选中
# ---------------------------------------------------------------------------


def test_active_name_comes_from_configuration(catalog_root, monkeypatch):
    make_model(catalog_root, "bge-small")
    monkeypatch.setattr(settings, "knowledge_onnx_model_name", "bge-small")
    assert onnx_catalog.active_model_name() == "bge-small"


def test_active_name_is_inferred_from_explicit_path(catalog_root, monkeypatch):
    """老部署用显式路径时，目录页也要能显示「哪个模型在用」。"""
    directory = make_model(catalog_root, "bge-small")
    monkeypatch.setattr(settings, "knowledge_onnx_model_path", str(directory / "model.onnx"))

    assert onnx_catalog.active_model_name() == "bge-small"


def test_explicit_path_outside_the_catalog_is_not_active(catalog_root, tmp_path, monkeypatch):
    outside = tmp_path / "elsewhere" / "model.onnx"
    outside.parent.mkdir()
    outside.write_bytes(_ONNX_BYTES)
    monkeypatch.setattr(settings, "knowledge_onnx_model_path", str(outside))

    assert onnx_catalog.active_model_name() == ""


# ---------------------------------------------------------------------------
# 4. 删除
# ---------------------------------------------------------------------------


def test_delete_removes_the_directory_and_returns_freed_bytes(catalog_root):
    directory = make_model(catalog_root, "old-model")

    freed = onnx_catalog.delete_model("old-model")

    assert not directory.exists()
    assert freed == len(_ONNX_BYTES) + len(_TOKENIZER.encode("utf-8"))


def test_delete_refuses_the_active_model(catalog_root, monkeypatch):
    make_model(catalog_root, "bge-small")
    monkeypatch.setattr(settings, "knowledge_onnx_model_name", "bge-small")

    with pytest.raises(AppError) as exc:
        onnx_catalog.delete_model("bge-small")
    assert exc.value.status_code == 409
    assert (catalog_root / "bge-small").exists()


def test_delete_rejects_unknown_model(catalog_root):
    with pytest.raises(AppError) as exc:
        onnx_catalog.delete_model("nope")
    assert exc.value.status_code == 404


def test_delete_rejects_path_traversal(catalog_root):
    with pytest.raises(AppError) as exc:
        onnx_catalog.delete_model("../outside")
    assert exc.value.status_code == 422


# ---------------------------------------------------------------------------
# 5. 与 provider 工厂接线
# ---------------------------------------------------------------------------


def test_provider_factory_resolves_the_model_by_name(catalog_root, monkeypatch):
    directory = make_model(catalog_root, "bge-small")
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "onnx")
    monkeypatch.setattr(settings, "knowledge_onnx_model_name", "bge-small")

    seen: dict[str, object] = {}

    def fake_build(**kwargs):
        seen.update(kwargs)
        return "provider"

    monkeypatch.setattr(onnx_embedding, "build_onnx_provider", fake_build)

    assert embeddings.get_embedding_provider() == "provider"
    assert seen["model_path"] == str(directory / "model.onnx")
    assert seen["tokenizer_path"] == str(directory / "tokenizer.json")


def test_provider_factory_falls_back_to_explicit_paths(catalog_root, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "onnx")
    model_path = tmp_path / "custom" / "model.onnx"
    tokenizer_path = tmp_path / "custom" / "tokenizer.json"
    monkeypatch.setattr(settings, "knowledge_onnx_model_path", str(model_path))
    monkeypatch.setattr(settings, "knowledge_onnx_tokenizer_path", str(tokenizer_path))

    seen: dict[str, object] = {}
    monkeypatch.setattr(onnx_embedding, "build_onnx_provider", lambda **kwargs: seen.update(kwargs) or "provider")

    assert embeddings.get_embedding_provider() == "provider"
    assert seen["model_path"] == str(model_path)
