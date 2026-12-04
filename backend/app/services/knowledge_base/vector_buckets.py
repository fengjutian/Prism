"""Stable random-hyperplane signatures for cosine candidate retrieval."""

import math
import operator
import random
from collections.abc import Sequence
from functools import lru_cache

_BANDS = 6
_BITS = 8
_WIDTH = 1 << _BITS


def supports_vector_index(model: str | None) -> bool:
    return bool(model and model.startswith(("remote:", "onnx:")))


@lru_cache(maxsize=4)
def _planes(dimension: int) -> tuple[tuple[float, ...], ...]:
    random_source = random.Random(601837 + dimension)
    return tuple(
        tuple(random_source.gauss(0, 1) for _ in range(dimension))
        for _ in range(_BANDS * _BITS)
    )


def vector_bucket_keys(vector: Sequence[float]) -> list[int]:
    """Index one bucket per band. Changing this signature requires a backfill."""
    if not vector or len(vector) > 8192 or not any(vector):
        return []
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
        return []
    keys = []
    signature = 0
    for index, plane in enumerate(_planes(len(vector))):
        bit = index % _BITS
        if math.fsum(map(operator.mul, plane, vector)) > 0:
            signature |= 1 << bit
        if bit == _BITS - 1:
            keys.append(index // _BITS * _WIDTH + signature)
            signature = 0
    return keys


def adjacent_buckets(keys: list[int]) -> list[int]:
    return [key ^ (1 << bit) for key in keys for bit in range(_BITS)]
