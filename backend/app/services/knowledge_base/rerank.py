"""Optional hosted reranking for an already authorized candidate set."""

import math
from urllib.parse import urlsplit

import httpx

from app.core.config import settings


def rerank_chunks(query: str, documents: list[str]) -> list[int] | None:
    base = settings.knowledge_rerank_base_url.strip().rstrip("/")
    model = settings.knowledge_rerank_model.strip()
    key = settings.knowledge_rerank_api_key.strip()
    timeout = settings.knowledge_rerank_timeout_seconds
    try:
        url = urlsplit(base)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or not model
            or not key
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            return None
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            response = client.post(
                f"{base}/rerank",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "query": query, "documents": documents, "top_n": len(documents)},
            )
            response.raise_for_status()
            results = response.json()["results"]
        if not isinstance(results, list) or len(results) != len(documents):
            return None
        scores: dict[int, float] = {}
        for row in results:
            index, score = row["index"], row["relevance_score"]
            if (
                type(index) is not int
                or not 0 <= index < len(documents)
                or index in scores
                or type(score) not in (float, int)
                or not math.isfinite(score)
            ):
                return None
            scores[index] = score
        return sorted(scores, key=lambda index: (-scores[index], index))
    except (httpx.HTTPError, AttributeError, ValueError, TypeError, KeyError, OverflowError):
        return None
