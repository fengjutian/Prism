"""ONNX 嵌入后端（接入层）。

**真实推理不进仓库**：`.onnx` 模型 ≥ 90 MB，各家许可证还不一样，
必须由部署方自己放。所以真实推理的用例用 `skipif` 标掉，靠环境变量指路；
接入层本身用假会话 / 假 tokenizer 测，**不需要装 onnxruntime / tokenizers**。

这里守三件事：

1. **默认路径逐字节不变**：local-hash 的向量、归一化、维度一个都不许动；
2. **换实现后老库不再静默检索全空**：嵌入实现对不上要报错，不是静默算 0 分；
3. **可选依赖不进默认路径**：没装 onnxruntime / tokenizers 也能跑全套功能。
"""

from __future__ import annotations

import hashlib
import importlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import KnowledgeBase
from app.services.knowledge_base import onnx_embedding
from app.services.knowledge_base.embeddings import (
    LocalHashEmbedding,
    cosine,
    get_embedding_provider,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]

DOC = """
预算管理的第一条原则是先冻结非必要支出。任何超过五万元的采购都需要财务复核。

项目排期方面，需求评审必须在开发开始前完成。延期超过三天的任务要升级到负责人。
""".strip()

# local-hash 的金标：同样的稳定哈希 + 同样的 L2 归一化，digest 必须一模一样。
# 这几个值是「默认路径逐字节不变」的锚点——实现一改，这里就红。
GOLDEN_DIGESTS = {
    "预算 超支": "415f76f9856e2053ad394a08eee376e7b1fa2aecfc566078c96e769da71330eb",
    "hello world": "6725395a89cb02ee33f037b8c37241fc56417df0dfc8d6bf8986ec3f3e37923d",
    "今天天气很好": "7b1bf8f308425dbb49e95f6a165acbfc47a3c9de68cd7285c1aa941d5c939ff7",
}

MODEL_ENV = "ONNX_EMBEDDING_MODEL"
TOKENIZER_ENV = "ONNX_EMBEDDING_TOKENIZER"
MIN_MODEL_BYTES = 90 * 1024 * 1024


def _installed(module_name: str) -> bool:
    try:
        importlib.import_module(module_name)
    except ImportError:
        return False
    return True


# ---------------------------------------------------------------------------
# 假实现
# ---------------------------------------------------------------------------


class _FakeEncoding:
    def __init__(self, ids: list[int], attention_mask: list[int]) -> None:
        self.ids = ids
        self.attention_mask = attention_mask


class _FakeTokenizer:
    """假 tokenizer：按给定映射造 token，没给就按字符截断造。"""

    def __init__(self, mapping: dict[str, list[int]] | None = None) -> None:
        self.mapping = mapping or {}
        self.batches: list[list[str]] = []

    def encode_batch(self, texts):
        self.batches.append(list(texts))
        encodings = []
        for text in texts:
            ids = self.mapping.get(text)
            if ids is None:
                ids = [ord(char) % 100 for char in text][:4]
            encodings.append(_FakeEncoding(ids, [1] * len(ids)))
        return encodings


class _FakeIO:
    def __init__(self, name: str, shape: list[int] | None = None) -> None:
        self.name = name
        self.shape = shape or []


class _FakeSession:
    """假 onnxruntime 会话。

    输出的数值刻意做成每个 (batch, 位置) 都不同的方向——这样「池化算错了」
    在断言里能看出来（所有行都共线的话，归一化后看起来一样）。
    """

    def __init__(
        self,
        *,
        dimension: int = 3,
        pooled: bool = False,
        inputs: tuple[str, ...] = ("input_ids", "attention_mask"),
        delay: float = 0.0,
    ) -> None:
        self.dimension = dimension
        self.pooled = pooled
        self.delay = delay
        self.calls = 0
        self.feeds: list[dict] = []
        self.thread_ids: list[int] = []
        self._inputs = [_FakeIO(name) for name in inputs]
        shape = ["batch", dimension] if pooled else ["batch", "seq", dimension]
        self._outputs = [_FakeIO("last_hidden_state", shape)]

    def get_inputs(self):
        return self._inputs

    def get_outputs(self):
        return self._outputs

    def run(self, output_names, input_feed):
        self.calls += 1
        self.feeds.append(input_feed)
        self.thread_ids.append(threading.get_ident())
        if self.delay:
            time.sleep(self.delay)
        rows = list(input_feed["input_ids"])
        batch = len(rows)
        width = len(rows[0]) if rows else 0
        hidden = []
        for batch_index in range(batch):
            if self.pooled:
                hidden.append(
                    [
                        float((batch_index + 1) * 7 + (axis + 1) * 3 + axis * axis)
                        for axis in range(self.dimension)
                    ]
                )
                continue
            row = []
            for position in range(width):
                row.append(
                    [
                        float((batch_index + 1) * 7 + (position + 1) * 3 + axis * axis)
                        for axis in range(self.dimension)
                    ]
                )
            hidden.append(row)
        return [hidden]


def _rows(value) -> list[list[int]]:
    """把（可能是 numpy 的）二维输入转成普通 list，便于断言。"""
    return [[int(item) for item in row] for row in value]


def _provider(session: _FakeSession | None = None, tokenizer=None, **kwargs):
    params = {
        "model_path": kwargs.pop("model_path", "bge-small-zh.onnx"),
        "tokenizer_path": kwargs.pop("tokenizer_path", "bge-small-zh/tokenizer.json"),
        "session": session if session is not None else _FakeSession(),
        "tokenizer": tokenizer if tokenizer is not None else _FakeTokenizer(),
    }
    params.update(kwargs)
    return onnx_embedding.OnnxEmbedding(**params)


# ---------------------------------------------------------------------------
# 默认路径：逐字节不变
# ---------------------------------------------------------------------------


def test_default_backend_is_local_hash():
    assert settings.knowledge_embedding_backend == "local-hash"
    provider = get_embedding_provider()
    assert isinstance(provider, LocalHashEmbedding)
    assert provider.name == "local-hash-v1"
    assert provider.dimension == 1024


@pytest.mark.parametrize("text", sorted(GOLDEN_DIGESTS))
def test_local_hash_vectors_are_byte_identical(text):
    """默认路径的向量必须和改造前一模一样。"""
    vector = LocalHashEmbedding().embed([text])[0]
    digest = hashlib.sha256(repr(vector).encode("utf-8")).hexdigest()
    assert digest == GOLDEN_DIGESTS[text]


def test_local_hash_dimension_is_still_1024():
    assert LocalHashEmbedding().dimension == 1024
    assert len(LocalHashEmbedding().embed(["x"])[0]) == 1024


def test_importing_the_onnx_backend_does_not_pull_optional_dependencies():
    """默认路径不 import onnxruntime / tokenizers——没装也得能跑。"""
    code = (
        "import sys;"
        "import app.services.knowledge_base.onnx_embedding;"
        "print('onnxruntime' in sys.modules, 'tokenizers' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False False"


# ---------------------------------------------------------------------------
# 后端切换
# ---------------------------------------------------------------------------


def test_onnx_backend_is_selected_by_config(monkeypatch):
    fake = _provider()
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "onnx")
    monkeypatch.setattr(onnx_embedding, "build_onnx_provider", lambda **kwargs: fake)
    assert get_embedding_provider() is fake


def test_unknown_backend_is_reported(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_embedding_backend", "nope")
    with pytest.raises(AppError) as excinfo:
        get_embedding_provider()
    assert excinfo.value.code == ErrorCode.INTERNAL_ERROR
    assert "未知的嵌入后端" in excinfo.value.message


def test_backend_name_is_read_with_a_fallback():
    """配置字段还没落地时用兜底值，不炸。"""
    from app.services.knowledge_base import embeddings as embeddings_module

    assert embeddings_module.configured_backend() == "local-hash"


# ---------------------------------------------------------------------------
# ONNX provider 的行为
# ---------------------------------------------------------------------------


def test_onnx_provider_reports_its_name_and_dimension():
    provider = _provider(session=_FakeSession(dimension=4))
    assert provider.dimension == 4
    assert provider.name == "onnx:bge-small-zh:4"


def test_onnx_provider_pools_with_the_attention_mask_and_normalises():
    session = _FakeSession(dimension=3)
    tokenizer = _FakeTokenizer({"ab": [1, 2, 3], "c": [4]})
    provider = _provider(session=session, tokenizer=tokenizer)

    vectors = provider.embed(["ab", "c"])
    assert len(vectors) == 2
    for vector in vectors:
        assert len(vector) == 3
        assert abs(sum(value * value for value in vector) ** 0.5 - 1.0) < 1e-9

    # "c" 只有一个 token 有效（后面是 padding），池化结果必须只算它自己。
    # 假会话第 1 行第 0 位的值 = (batch+1)*7 + (pos+1)*3 + axis² = 14 + 3 + axis²
    # → [17, 18, 21]；padding 位（mask=0）必须被排除在外。
    expected = [17.0 / 1054**0.5, 18.0 / 1054**0.5, 21.0 / 1054**0.5]
    assert vectors[1] == pytest.approx(expected)
    # 两条文本的方向不同，不能被池化成同一个向量。
    assert vectors[0] != pytest.approx(vectors[1])


def test_onnx_provider_builds_the_input_the_model_asks_for():
    session = _FakeSession(
        dimension=2,
        inputs=("input_ids", "attention_mask", "token_type_ids"),
    )
    tokenizer = _FakeTokenizer({"a": [1], "bb": [2, 3]})
    provider = _provider(session=session, tokenizer=tokenizer)

    provider.embed(["a", "bb"])

    feed = session.feeds[0]
    assert _rows(feed["input_ids"]) == [[1, 0], [2, 3]]
    assert _rows(feed["attention_mask"]) == [[1, 0], [1, 1]]
    assert _rows(feed["token_type_ids"]) == [[0, 0], [0, 0]]


def test_onnx_provider_rejects_an_unknown_model_input():
    session = _FakeSession(inputs=("input_ids", "attention_mask", "position_ids"))
    provider = _provider(session=session)
    with pytest.raises(AppError) as excinfo:
        provider.embed(["x"])
    assert excinfo.value.code == ErrorCode.MODEL_NOT_CONFIGURED
    assert "position_ids" in excinfo.value.message


def test_onnx_inference_runs_in_its_own_thread():
    """onnxruntime 的会话不可重入：推理必须跑在专属线程里，不能是调用方线程。"""
    session = _FakeSession()
    provider = _provider(session=session)
    provider.embed(["x"])
    assert session.thread_ids
    assert session.thread_ids[0] != threading.get_ident()


def test_onnx_provider_splits_batches_by_the_size_limit():
    session = _FakeSession()
    provider = _provider(session=session, max_batch=2)
    vectors = provider.embed(["a", "b", "c", "d", "e"])
    assert len(vectors) == 5
    assert session.calls == 3


def test_onnx_provider_reports_a_timeout():
    session = _FakeSession(delay=0.5)
    provider = _provider(session=session, timeout_seconds=0.05)
    with pytest.raises(AppError) as excinfo:
        provider.embed(["x"])
    assert "超时" in excinfo.value.message


def test_onnx_provider_handles_a_pooled_model_output():
    session = _FakeSession(dimension=2, pooled=True)
    provider = _provider(session=session)
    vectors = provider.embed(["x"])
    assert len(vectors) == 1
    assert len(vectors[0]) == 2
    assert abs(sum(value * value for value in vectors[0]) ** 0.5 - 1.0) < 1e-9


def test_onnx_provider_is_cached():
    """会话加载一次要几百毫秒到几秒，不能每次调用都重建。"""
    onnx_embedding.reset_provider_cache()
    first = onnx_embedding.build_onnx_provider(
        model_path="a.onnx",
        tokenizer_path="a.json",
        session=_FakeSession(),
        tokenizer=_FakeTokenizer(),
    )
    second = onnx_embedding.build_onnx_provider(
        model_path="a.onnx",
        tokenizer_path="a.json",
        session=_FakeSession(),
        tokenizer=_FakeTokenizer(),
    )
    assert first is second


# ---------------------------------------------------------------------------
# 可选依赖缺失时的报错
# ---------------------------------------------------------------------------


def test_missing_model_file_is_reported(tmp_path):
    with pytest.raises(AppError) as excinfo:
        onnx_embedding.OnnxEmbedding(
            model_path=str(tmp_path / "nope.onnx"),
            tokenizer_path=str(tmp_path / "tokenizer.json"),
        )
    assert excinfo.value.code == ErrorCode.MODEL_NOT_CONFIGURED
    assert "不存在" in excinfo.value.message


def test_missing_tokenizer_file_is_reported(tmp_path):
    with pytest.raises(AppError) as excinfo:
        onnx_embedding._load_tokenizer(str(tmp_path / "nope.json"))
    assert excinfo.value.code == ErrorCode.MODEL_NOT_CONFIGURED
    assert "不存在" in excinfo.value.message


@pytest.mark.skipif(
    _installed("tokenizers"), reason="装了 tokenizers 就走真实加载分支了"
)
def test_missing_tokenizer_dependency_is_reported(tmp_path):
    fake = tmp_path / "tokenizer.json"
    fake.write_text("{}", encoding="utf-8")
    with pytest.raises(AppError) as excinfo:
        onnx_embedding._load_tokenizer(str(fake))
    assert excinfo.value.code == ErrorCode.MODEL_NOT_CONFIGURED
    assert "tokenizers" in excinfo.value.message


@pytest.mark.skipif(
    _installed("onnxruntime"), reason="装了 onnxruntime 就走真实加载分支了"
)
def test_missing_onnxruntime_dependency_is_reported(tmp_path):
    fake = tmp_path / "model.onnx"
    fake.write_bytes(b"not-a-real-model")
    with pytest.raises(AppError) as excinfo:
        onnx_embedding._load_session(str(fake))
    assert excinfo.value.code == ErrorCode.MODEL_NOT_CONFIGURED
    assert "onnxruntime" in excinfo.value.message


# ---------------------------------------------------------------------------
# 维度不匹配 → 显式报错
# ---------------------------------------------------------------------------


def test_cosine_rejects_a_dimension_mismatch():
    with pytest.raises(AppError) as excinfo:
        cosine([1.0, 0.0], [1.0, 0.0, 0.0])
    assert excinfo.value.code == ErrorCode.CONFLICT
    assert excinfo.value.status_code == 409
    assert "维度不一致" in excinfo.value.message


def test_cosine_keeps_zero_for_empty_vectors():
    """空向量是「没存向量」，不是维度冲突——行为不变。"""
    assert cosine([], []) == 0.0
    assert cosine([1.0], []) == 0.0
    assert cosine([], [1.0]) == 0.0


# ---------------------------------------------------------------------------
# 知识库级：换实现后老库不再静默检索全空
# ---------------------------------------------------------------------------


def _create_base(client, name: str = "向量库") -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _add_doc(client, base_id: str, name: str = "手册") -> dict:
    response = client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents",
        json={"name": name, "content": DOC},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _force_embedding_model(base_id: str, value: str) -> None:
    with SessionLocal() as db:
        record = db.get(KnowledgeBase, base_id)
        assert record is not None
        record.embedding_model = value
        db.commit()


def test_search_rejects_a_knowledge_base_built_with_another_embedding(client):
    base = _create_base(client)
    _add_doc(client, base["id"])
    _force_embedding_model(base["id"], "onnx:bge-small-zh:768")

    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        json={"query": "预算超支"},
    )
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["error"]["code"] == "conflict"
    assert "另一个嵌入实现" in body["error"]["message"]
    assert "local-hash-v1" in body["error"]["message"]


def test_reindexing_makes_the_knowledge_base_searchable_again(client):
    base = _create_base(client)
    _add_doc(client, base["id"])
    _force_embedding_model(base["id"], "onnx:bge-small-zh:768")

    # 库里的向量是旧实现：往同一个库再写新实现的向量会让检索静默错乱，
    # 所以这里必须先拒绝，而不是悄悄混进去。
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "重建", "content": DOC},
    )
    assert response.status_code == 409, response.text
    assert "另一个嵌入实现" in response.json()["error"]["message"]

    # 整库重建把记录的实现换成当前实现，之后既能继续写入也能检索
    rebuilt = client.post(f"/api/v1/knowledge-bases/{base['id']}/reindex")
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["embedding_model"] == "local-hash-v1"

    with SessionLocal() as db:
        record = db.get(KnowledgeBase, base["id"])
        assert record is not None
        assert record.embedding_model == "local-hash-v1"

    _add_doc(client, base["id"], name="重建")

    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        json={"query": "预算超支"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["count"] >= 1


def test_search_still_works_with_the_default_backend(client):
    base = _create_base(client)
    _add_doc(client, base["id"])
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        json={"query": "预算超支"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["count"] >= 1


# ---------------------------------------------------------------------------
# 真实推理（默认跳过）
# ---------------------------------------------------------------------------


def _e2e_model() -> Path | None:
    raw = os.environ.get(MODEL_ENV, "")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_file() or path.stat().st_size < MIN_MODEL_BYTES:
        return None
    return path


E2E_MODEL = _e2e_model()
E2E_TOKENIZER = os.environ.get(TOKENIZER_ENV, "")


@pytest.mark.e2e
@pytest.mark.skipif(
    E2E_MODEL is None or not E2E_TOKENIZER,
    reason=f"没有真实 ONNX 模型（{MODEL_ENV} 指向 ≥90MB 的 .onnx + {TOKENIZER_ENV}）",
)
def test_real_onnx_inference():
    provider = onnx_embedding.OnnxEmbedding(
        model_path=str(E2E_MODEL),
        tokenizer_path=E2E_TOKENIZER,
    )
    vectors = provider.embed(["预算超支了怎么办", "今天天气很好"])
    assert len(vectors) == 2
    assert all(len(vector) == provider.dimension for vector in vectors)
    for vector in vectors:
        assert abs(sum(value * value for value in vector) ** 0.5 - 1.0) < 1e-6
    # 语义模型：近义句应该比无关句更相似（哈希向量做不到这一点）。
    paraphrase = provider.embed(["预算控制要收紧"])[0]
    assert cosine(vectors[0], paraphrase) > cosine(vectors[0], vectors[1])
