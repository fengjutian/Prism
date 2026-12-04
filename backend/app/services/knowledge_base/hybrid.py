"""BM25 ranking over scanned chunks and reciprocal rank fusion."""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z0-9_]{2,}")
_IDENTIFIER = re.compile(r"\b[a-z0-9]+(?:[-_.][a-z0-9]+)+\b")


def _terms(text: str) -> Counter[str]:
    lowered = text.lower()
    terms = Counter(_WORD.findall(lowered))
    terms.update(_IDENTIFIER.findall(lowered))
    for run in _CJK_RUN.findall(lowered):
        terms.update(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    return terms


def indexed_terms(text: str) -> list[str]:
    """Stable keyword index vocabulary, including CJK bigrams and full identifiers."""
    return sorted(term for term in _terms(text) if len(term) <= 64)


def bm25_scores(query: str, texts: Sequence[str]) -> list[float]:
    query_terms = _terms(query)
    documents = [_terms(text) for text in texts]
    lengths = [sum(terms.values()) for terms in documents]
    if not documents or not sum(lengths) or not query_terms:
        return [0.0] * len(texts)
    average_length = sum(lengths) / len(documents)
    frequencies: Counter[str] = Counter()
    for terms in documents:
        frequencies.update(query_terms.keys() & terms.keys())
    idf = {
        term: math.log1p((len(documents) - frequency + 0.5) / (frequency + 0.5))
        for term, frequency in frequencies.items()
    }
    k1, b = 1.2, 0.75
    return [
        sum(
            idf[term] * terms[term] * (k1 + 1)
            / (terms[term] + k1 * (1 - b + b * length / average_length))
            for term in sorted(query_terms.keys() & terms.keys())
        )
        for terms, length in zip(documents, lengths, strict=True)
    ]


def positive_ranks(scores: Sequence[float]) -> dict[int, int]:
    ordered = sorted(
        (index for index, score in enumerate(scores) if score > 0),
        key=lambda index: (-scores[index], index),
    )
    return {index: rank for rank, index in enumerate(ordered, start=1)}


def fuse_scores(
    keyword: Sequence[float], keyword_ranks: dict[int, int], semantic_ranks: dict[int, int]
) -> list[tuple[int, float]]:
    scores: dict[int, float] = defaultdict(float)
    rank_constant = 60
    for ranks in (keyword_ranks, semantic_ranks):
        for index, rank in ranks.items():
            scores[index] += (rank_constant + 1) / (2 * (rank_constant + rank))
    return sorted(scores.items(), key=lambda item: (-item[1], -keyword[item[0]], item[0]))
