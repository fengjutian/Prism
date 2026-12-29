"""OpenAI-compatible embedding client configured from a dataclass or environment."""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

_ENV_PREFIX = "PRISM_TOOLS_EMBEDDING_"
_ALIAS_PREFIX = "KNOWLEDGE_REMOTE_EMBEDDING_"
_RETRYABLE_HTTP = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


def _integer(value, default, name):
    if value in {"", None}:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _number(value, default, name):
    if value in {"", None}:
        return default
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number") from exc


@dataclass(frozen=True)
class EmbeddingConfig:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    dimension: int
    batch_size: int = 16
    timeout_seconds: float = 20.0
    max_retries: int = 2
    retry_backoff_seconds: float = 0.5

    @classmethod
    def from_env(cls, environ=None):
        values = os.environ if environ is None else environ

        def read(name):
            value = values.get(_ENV_PREFIX + name)
            if value is None:
                value = values.get(_ALIAS_PREFIX + name)
            return value.strip() if isinstance(value, str) else ""

        base_url = read("BASE_URL")
        api_key = read("API_KEY")
        model = read("MODEL")
        dimension = _integer(read("DIMENSION"), 0, "DIMENSION")
        batch_size = _integer(read("BATCH_SIZE"), 16, "BATCH_SIZE")
        timeout_seconds = _number(read("TIMEOUT_SECONDS"), 20.0, "TIMEOUT_SECONDS")
        max_retries = _integer(read("MAX_RETRIES"), 2, "MAX_RETRIES")
        retry_backoff_seconds = _number(read("RETRY_BACKOFF_SECONDS"), 0.5, "RETRY_BACKOFF_SECONDS")
        if not any((base_url, api_key, model, dimension)):
            return None
        return cls(
            base_url=base_url,
            api_key=api_key,
            model=model,
            dimension=dimension,
            batch_size=batch_size,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            retry_backoff_seconds=retry_backoff_seconds,
        )


class RemoteEmbedding:
    def __init__(self, config: EmbeddingConfig):
        if not isinstance(config, EmbeddingConfig):
            raise TypeError("config must be an EmbeddingConfig")
        base_url = config.base_url.strip().rstrip("/")
        parts = urlsplit(base_url)
        if (
            not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError("Embedding base_url is invalid")
        if parts.scheme != "https" and not (
            parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Embedding base_url must use HTTPS or a loopback HTTP address")
        if not config.model.strip() or not config.api_key.strip():
            raise ValueError("Embedding model and api_key are required")
        if not isinstance(config.dimension, int) or isinstance(config.dimension, bool) or config.dimension <= 0:
            raise ValueError("Embedding dimension must be a positive integer")
        if (
            not isinstance(config.batch_size, int)
            or isinstance(config.batch_size, bool)
            or not 1 <= config.batch_size <= 128
        ):
            raise ValueError("Embedding batch_size must be within 1-128")
        if not math.isfinite(config.timeout_seconds) or config.timeout_seconds <= 0:
            raise ValueError("Embedding timeout_seconds must be positive")
        if (
            not isinstance(config.max_retries, int)
            or isinstance(config.max_retries, bool)
            or not 0 <= config.max_retries <= 10
        ):
            raise ValueError("Embedding max_retries must be within 0-10")
        if (
            not math.isfinite(config.retry_backoff_seconds)
            or config.retry_backoff_seconds < 0
            or config.retry_backoff_seconds > 60
        ):
            raise ValueError("Embedding retry_backoff_seconds must be within 0-60")
        self._endpoint = base_url if base_url.endswith("/embeddings") else f"{base_url}/embeddings"
        self._api_key = config.api_key.strip()
        self._model = config.model.strip()
        self._batch_size = config.batch_size
        self._timeout = config.timeout_seconds
        self._max_retries = config.max_retries
        self._retry_backoff_seconds = config.retry_backoff_seconds
        self.dimension = config.dimension
        identity = hashlib.sha256(f"{self._endpoint}\n{self._model}\n{self.dimension}".encode()).hexdigest()[:40]
        self.name = f"remote:{identity}"

    def embed(self, texts):
        items = list(texts)
        if any(not isinstance(text, str) for text in items):
            raise ValueError("Embedding input must contain strings")
        if not items:
            return []
        vectors = []
        for start in range(0, len(items), self._batch_size):
            batch = items[start : start + self._batch_size]
            request = Request(
                self._endpoint,
                data=json.dumps({"model": self._model, "input": batch}).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                payload = self._request(request)
                vectors.extend(self._read(payload, len(batch)))
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                raise ValueError("Embedding request failed or returned invalid vectors") from exc
        return vectors

    def _request(self, request):
        for attempt in range(self._max_retries + 1):
            try:
                with urlopen(request, timeout=self._timeout) as response:
                    return json.load(response)
            except HTTPError as exc:
                if attempt >= self._max_retries or exc.code not in _RETRYABLE_HTTP:
                    raise ValueError("Embedding request failed") from exc
            except (URLError, OSError, HTTPException):
                if attempt >= self._max_retries:
                    raise ValueError("Embedding request failed") from None
            self._wait(attempt)
        raise ValueError("Embedding request failed")

    def _wait(self, attempt):
        if self._retry_backoff_seconds > 0:
            time.sleep(min(self._retry_backoff_seconds * (2**attempt), 30.0))

    def _read(self, payload, count):
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or len(data) != count:
            raise ValueError("Invalid embedding count")
        vectors = {}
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
