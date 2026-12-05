"""Online embeddings via an OpenAI-compatible endpoint."""

import hashlib
import math
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode


class RemoteEmbedding:
    def __init__(self) -> None:
        base_url = settings.knowledge_remote_embedding_base_url.strip().rstrip("/")
        self._model = settings.knowledge_remote_embedding_model.strip()
        self._key = settings.knowledge_remote_embedding_api_key.strip()
        self.dimension = settings.knowledge_remote_embedding_dimension
        self._batch_size = settings.knowledge_remote_embedding_batch_size
        self._timeout = settings.knowledge_remote_embedding_timeout_seconds
        url = urlsplit(base_url)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or not self._model
            or not self._key
            or self.dimension <= 0
            or not 1 <= self._batch_size <= 128
            or not math.isfinite(self._timeout)
            or self._timeout <= 0
            or not 0 <= settings.knowledge_remote_embedding_min_score <= 1
        ):
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "在线 Embedding 配置无效，请检查 HTTPS 地址、模型、密钥、维度和请求参数",
                status_code=503,
            )
        self._endpoint = f"{base_url}/embeddings"
        identity = hashlib.sha256(f"{self._endpoint}\n{self._model}\n{self.dimension}".encode()).hexdigest()[:40]
        self.name = f"remote:{identity}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        try:
            with httpx.Client(timeout=self._timeout, follow_redirects=False) as client:
                for start in range(0, len(texts), self._batch_size):
                    batch = texts[start : start + self._batch_size]
                    response = client.post(
                        self._endpoint,
                        headers={"Authorization": f"Bearer {self._key}"},
                        json={"model": self._model, "input": batch},
                    )
                    response.raise_for_status()
                    vectors.extend(self._read_batch(response.json(), len(batch)))
        except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError):
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "在线 Embedding 请求失败或返回格式无效，请检查供应商状态、模型和向量维度",
                status_code=502,
            ) from None
        return vectors

    def _read_batch(self, payload: object, count: int) -> list[list[float]]:
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or len(data) != count:
            raise ValueError("Invalid embedding count")
        vectors: dict[int, list[float]] = {}
        for item in data:
            if not isinstance(item, dict):
                raise ValueError("Invalid embedding item")
            index, vector = item["index"], item["embedding"]
            if type(index) is not int or not 0 <= index < count or index in vectors:
                raise ValueError("Invalid embedding index")
            if not isinstance(vector, list) or len(vector) != self.dimension:
                raise ValueError("Invalid embedding dimension")
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
                raise ValueError("Invalid embedding value")
            norm = math.hypot(*vector)
            if not math.isfinite(norm) or norm == 0:
                raise ValueError("Invalid embedding norm")
            vectors[index] = [value / norm for value in vector]
        return [vectors[index] for index in range(count)]
