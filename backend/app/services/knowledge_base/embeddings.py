"""向量化。

**默认实现是本地确定性哈希向量，不是语义模型。** 理由：接真 embedding 需要模型
下载或云 API，对自托管是额外依赖；但"接口先定下来"比"先接一个模型"更重要——
上层（切块、检索、工具）完全不需要知道用的是哪种向量。

`local-hash-v1` 的做法：中文按字符二元组、英文按词做特征，用 SHA-256 把特征
映射到固定维度并累加，最后 L2 归一化。它是**词面**相似度，能把"预算 超支"和
"预算 控制"拉到一起，但不懂同义改写——这正是需要换成真模型的地方。

## 后端可切换

`KNOWLEDGE_EMBEDDING_BACKEND` 决定用哪个实现：

| 值 | provider | 维度 | 依赖 |
|---|---|---|---|
| `local-hash`（默认） | `LocalHashEmbedding` | 1024 | 无 |
| `onnx` | `OnnxEmbedding`（`onnx_embedding.py`） | 由模型决定 | onnxruntime + tokenizers + 模型文件 |

**默认路径逐字节不变**：不 opt-in 就还是 `local-hash`，同样的稳定哈希、同样的
L2 归一化、同样的 1024 维。

换实现会改变向量空间，老知识库必须**重建索引**。检索时会比对
`knowledge_bases.embedding_model` 与当前 provider 的名字，**不一致直接报错**——
不静默算出一个「检索全空」的结果。
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import partial
from importlib import import_module
from typing import Any, Protocol

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.knowledge_base.remote_embedding import RemoteEmbedding

_load_onnx_catalog = partial(import_module, "app.services.knowledge_base.onnx_catalog")
_load_onnx_embedding = partial(import_module, "app.services.knowledge_base.onnx_embedding")


# local-hash 的向量维度。**只属于 local-hash 这一种实现**——
# 别的实现（ONNX）由模型自己报告维度，见 `EmbeddingProvider.dimension`。
LOCAL_HASH_DIMENSION = 1024

# 后端名的别名：写错一点点不至于把整个服务打成 500。
_LOCAL_HASH_ALIASES = frozenset({"", "local-hash", "local_hash", "hash", "local"})

_CJK = re.compile(r"[\u4e00-\u9fff]")
_WORD = re.compile(r"[a-z0-9_]{2,}")


def lexical_features(text: str) -> set[str]:
    """词面特征（中文二元组 + 英文单词），用于检索前的硬门控。

    哈希向量在短文本上会有可观的随机相似度（实测无关查询也能到 0.14），
    单靠余弦阈值会把噪音当成命中。既然默认向量本身就是词面的，
    就再要求"至少共享一个词面特征"，把明显无关的结果直接拒掉。
    """
    lowered = (text or "").lower()
    chars = _CJK.findall(lowered)
    bigrams = {f"{chars[index]}{chars[index + 1]}" for index in range(len(chars) - 1)}
    return bigrams | set(_WORD.findall(lowered))


class EmbeddingProvider(Protocol):
    name: str

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _features(text: str) -> dict[str, float]:
    lowered = (text or "").lower()
    features: dict[str, float] = {}

    chars = _CJK.findall(lowered)
    for index in range(len(chars) - 1):
        bigram = f"{chars[index]}{chars[index + 1]}"
        features[bigram] = features.get(bigram, 0.0) + 1.0
    for char in chars:
        features[char] = features.get(char, 0.0) + 0.3
    for word in _WORD.findall(lowered):
        features[word] = features.get(word, 0.0) + 1.5
    return features


def _bucket(token: str) -> int:
    # 必须用稳定哈希：Python 内置 hash() 每个进程加盐，重启后向量就变了
    digest = hashlib.sha256(token.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % LOCAL_HASH_DIMENSION


class LocalHashEmbedding:
    """确定性、无外部依赖的词袋哈希向量。"""

    name = "local-hash-v1"

    @property
    def dimension(self) -> int:
        return LOCAL_HASH_DIMENSION

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * LOCAL_HASH_DIMENSION
            for token, weight in _features(text).items():
                vector[_bucket(token)] += weight
            vectors.append(normalize(vector))
        return vectors


def normalize(vector: list[float]) -> list[float]:
    """L2 归一化。零向量原样返回（除零没有意义）。"""
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]


def cosine(left: list[float], right: list[float]) -> float:
    """余弦相似度（两边都已归一化，点积就是余弦）。

    **维度不等直接报错**，不再静默返回 0.0：0.0 分会被上层当成「没有命中」，
    而真实原因是两边的向量根本不是一个实现算出来的——老知识库换了嵌入后端
    就会「检索全空却不报错」。空向量（没存向量）仍然返回 0.0，那是数据缺失，
    不是维度冲突。
    """
    if not left or not right:
        return 0.0
    if len(left) != len(right):
        raise AppError(
            ErrorCode.CONFLICT,
            f"向量维度不一致（{len(left)} vs {len(right)}），不能计算相似度："
            "这个知识库是用另一个嵌入实现建的，需要重建索引",
            status_code=409,
        )
    return sum(a * b for a, b in zip(left, right, strict=False))


def _setting(name: str, default: Any) -> Any:
    """读配置项。带兜底：配置字段还没落地时也不会炸。"""
    value = getattr(settings, name, None)
    return default if value is None else value


def configured_backend() -> str:
    """当前配置的嵌入后端名（小写、去空白）。"""
    return str(_setting("knowledge_embedding_backend", "local-hash") or "local-hash").strip().lower()


def get_embedding_provider() -> EmbeddingProvider:
    """返回当前生效的嵌入实现。

    默认 `local-hash`——**不 opt-in 就不变**。onnx 后端是懒加载的：
    默认路径既不 import `onnxruntime`，也不 import `tokenizers`。
    """
    backend = configured_backend()
    if backend == "remote":
        return RemoteEmbedding()
    if backend in _LOCAL_HASH_ALIASES:
        return LocalHashEmbedding()
    if backend == "onnx":
        # 延迟 import：默认路径不碰这两个可选依赖。
        onnx_catalog = _load_onnx_catalog()
        onnx_embedding = _load_onnx_embedding()

        # 名字优先：走目录解析会顺带校验「两个文件都在、都非空」，
        # 配错的话在这一步就 424，而不是等第一次检索。
        model_name = str(_setting("knowledge_onnx_model_name", "") or "").strip()
        if model_name:
            model_path, tokenizer_path = onnx_catalog.resolve_model(model_name)
        else:
            model_path = str(_setting("knowledge_onnx_model_path", "") or "")
            tokenizer_path = str(_setting("knowledge_onnx_tokenizer_path", "") or "")
        return onnx_embedding.build_onnx_provider(
            model_path=model_path,
            tokenizer_path=tokenizer_path,
            max_batch=int(_setting("knowledge_onnx_max_batch", 16)),
            timeout_seconds=float(_setting("knowledge_onnx_timeout_seconds", 10.0)),
        )
    raise AppError(
        ErrorCode.INTERNAL_ERROR,
        f"未知的嵌入后端：{backend}（可用：local-hash / onnx / remote）",
        status_code=500,
    )
